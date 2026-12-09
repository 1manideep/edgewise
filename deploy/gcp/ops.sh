#!/usr/bin/env bash
# ops.sh: day-to-day control of the Edgewise VM.
#
#   ./ops.sh status                 the VM, its address, and what the services say
#   ./ops.sh logs [edgewise|runner|caddy|health|idle|schedule|release] [-f]   recent logs (default: edgewise)
#   ./ops.sh ssh [command...]       a shell on the VM (through IAP unless SSH_MODE=open)
#   ./ops.sh secret                 set the race's API key in Secret Manager (hidden prompt)
#   ./ops.sh claude-token           set the compare runner's Claude Code token (from claude setup-token;
#                                   hidden prompt), then restart the runner so it uses it
#   ./ops.sh runner check           what the compare runner has and lacks (prints no secret)
#   ./ops.sh runner once "QUESTION" one real compare run from the VM, steps as they come (uses the plan)
#   ./ops.sh runner show | set NAME=VALUE | unset NAME | restart     its settings, changed by hand
#   ./ops.sh idle-stop on MINUTES | off | status    stop the VM by itself after MINUTES with no visitor
#   ./ops.sh schedule set [--go-live <UTC>] [--stop-at <UTC>]   from go-live idle stop is off for good (on 24/7;
#                                   Google starts the VM for it); at stop-at the VM powers off (disk and IP kept)
#   ./ops.sh schedule status | clear [--go-live|--stop-at]      what is set, here, at Google and on the VM; the cost
#   ./ops.sh stop                   stop the VM (compute billing stops; disk and IP still cost about $6.65 a month)
#   ./ops.sh start                  start it again (the services come back by themselves)
#   ./ops.sh resize MACHINE_TYPE    change the machine size (stops the VM for about two minutes)
#   ./ops.sh teardown [--project]   delete the VM, disk and IP (and with --project, the whole project)
#   ./ops.sh cost                   the link to this project's cost report in the Google console
#
# Add --dry-run anywhere to see what would run without running it.

set -Eeuo pipefail
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

args=()
for a in "$@"; do
  if [[ "$a" == --dry-run ]]; then DRY_RUN=1; else args+=("$a"); fi
done
set -- ${args[@]+"${args[@]}"}
cmd="${1:-}"; shift || true

if [[ -z "$cmd" || "$cmd" == -h || "$cmd" == --help || "$cmd" == help ]]; then
  sed -n '2,25p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
fi
check_runner_settings
if [[ "$DRY_RUN" != 1 ]]; then require_login; fi

# remote <command>: run a command on the VM, or in a dry run say what would run there.
remote() {
  if [[ "$DRY_RUN" == 1 ]]; then
    printf '  [dry-run] on %s: %s\n' "$VM_NAME" "$*" >&2
    return 0
  fi
  vm_ssh "$@"
}
need_runner() { [[ "$RUNNER" == on ]] || die "the compare runner is off (RUNNER=off): turn it on and run ./provision.sh"; }

# ---- the schedule (./ops.sh schedule) -----------------------------------------------------------------
# The times live in the VM's metadata, which can be changed while the VM is stopped (that is how a
# stop-at that keeps powering it off is cleared), and the VM copies them at every boot and on every
# change (vm/edgewise-schedule). Google's side is one instance schedule that starts the VM for go-live.
META_GO=edgewise-go-live-at
META_STOP=edgewise-stop-at
POLICY_PREFIX=edgewise-go-live-
START_ROLE_ID=edgewiseScheduleStartStop
# Google may begin a scheduled start up to 15 minutes late (see google_start), so it is asked for this
# many minutes before go-live; edgewise-idle-stop holds the VM on from 30 minutes before go-live.
START_EARLY_MIN=15

vm_state() {
  capture gcloud compute instances describe "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" --format='value(status)'
}

# schedule_now: sets CUR_GO and CUR_STOP from the VM's metadata (empty when not set, or in a dry run).
schedule_now() {
  local items key value
  CUR_GO="" CUR_STOP=""
  items="$(capture gcloud compute instances describe "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" \
    --flatten='metadata.items[]' --format='csv[no-heading](metadata.items.key,metadata.items.value)')"
  while IFS=, read -r key value; do
    case "$key" in
      "$META_GO") CUR_GO="$value" ;;
      "$META_STOP") CUR_STOP="$value" ;;
    esac
  done <<<"$items"
  if [[ -n "$CUR_GO" ]] && ! CUR_GO="$(clock_norm "$CUR_GO")"; then warn "the VM's $META_GO is not a UTC time; treated as not set"; CUR_GO=""; fi
  if [[ -n "$CUR_STOP" ]] && ! CUR_STOP="$(clock_norm "$CUR_STOP")"; then warn "the VM's $META_STOP is not a UTC time; treated as not set"; CUR_STOP=""; fi
}

# when_line <label> <UTC time or empty> [note]: the time in UTC, Pacific and Central.
when_line() {
  local e
  if [[ -z "$2" ]]; then info "$(printf '%-9s not set' "$1")"; return 0; fi
  e="$(clock_parse "$2")"
  info "$(printf '%-9s %s   %s   %s%s' "$1" "$2" "$(clock_in America/Los_Angeles "$e")" "$(clock_in America/Chicago "$e")" "${3:+   $3}")"
}

# cost_lines <go-live> <stop-at>: the compute days between them at the README's daily figure, against the cap.
cost_lines() {
  local go="$1" stop="$2" g s cap_at
  if [[ -z "$go" || -z "$stop" ]]; then
    info "cost: set both go-live and stop-at to see the days on 24/7 against the \$$SPEND_CAP_USD cap"
  else
    g="$(clock_parse "$go")" s="$(clock_parse "$stop")"
    awk -v sec=$((s - g)) -v r="$VM_DAY_USD" -v cap="$SPEND_CAP_USD" 'BEGIN {
      d = sec / 86400; c = d * r
      printf "        on 24/7    %.2f days x $%.2f a day = $%.2f   (cap $%s: %s)\n", d, r, c, cap, (c <= cap + 0.005 ? "within it" : "OVER IT by $" sprintf("%.2f", c - cap))
    }' >&2
    cap_at="$(awk -v g="$g" -v r="$VM_DAY_USD" -v cap="$SPEND_CAP_USD" 'BEGIN { printf "%d", g + cap / r * 86400 }')"
    when_line "cap at" "$(clock_iso "$cap_at")" "(a stop-at here spends the whole \$$SPEND_CAP_USD from go-live)"
  fi
  info "Not in that line: the days before go-live (\$$VM_DAY_USD a day on, \$$VM_STOPPED_DAY_USD stopped). A stopped VM"
  info "still bills its disk and IP, about \$$VM_STOPPED_DAY_USD a day (\$6.65 a month), until ./ops.sh teardown."
  info "The real spend so far: ./ops.sh cost"
}

attached_policies() {
  capture gcloud compute instances describe "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" \
    --flatten='resourcePolicies[]' --format='value(resourcePolicies.basename())'
}

# drop_go_live_policies [keep]: detach and delete every edgewise-go-live-* instance schedule but <keep>.
# Only the schedule goes: nothing here touches the VM, its disk or its IP.
drop_go_live_policies() {
  local keep="${1:-}" p
  for p in $(attached_policies); do
    [[ "$p" == "$POLICY_PREFIX"* && "$p" != "$keep" ]] || continue
    run gcloud compute instances remove-resource-policies "$VM_NAME" --resource-policies="$p" --zone "$ZONE" --project "$PROJECT_ID"
    run gcloud compute resource-policies delete "$p" --region "$REGION" --project "$PROJECT_ID" --quiet
    ok "the old start $p is detached and deleted"
  done
}

start_agent() {
  local num
  num="$(capture gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
  echo "service-${num:-PROJECT_NUMBER}@compute-system.iam.gserviceaccount.com"
}

# google_start <go-live epoch>: an instance schedule that starts the VM once, just before go-live.
#
# What Google's docs require ("Schedule a VM to start and stop", Required roles, Compute Engine Service
# Agent required roles: https://cloud.google.com/compute/docs/instances/schedule-instance-start-stop):
# the Compute Engine Service Agent (service-PROJECT_NUMBER@compute-system.iam.gserviceaccount.com) needs
# compute.instances.start and compute.instances.stop on the project. The doc names Compute Instance Admin
# (v1) and allows a custom role instead; this grants a custom role with exactly those two permissions, the
# least the doc allows. The same page: a start may begin up to 15 minutes past its time; a VM follows one
# instance schedule, in its own region; a schedule is detached before it is deleted.
google_start() {
  local go="$1" start name cron end agent role mo d h mi other=""
  start=$((go - START_EARLY_MIN * 60))
  name="$POLICY_PREFIX$(clock_iso "$go" | sed -E 's/^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}).*/\1\2\3-\4\5/')"
  read -r mo d h mi <<<"$(clock_iso "$start" | sed -E 's/^[0-9]{4}-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}).*/\1 \2 \3 \4/')"
  cron="$((10#$mi)) $((10#$h)) $((10#$d)) $((10#$mo)) *"
  end="$(clock_iso $((go + 3600)))"
  agent="$(start_agent)"
  role="projects/$PROJECT_ID/roles/$START_ROLE_ID"

  step "Google's side: start the VM for go-live"
  when_line "start at" "$(clock_iso "$start")" "(cron '$cron' UTC; the schedule ends $end, so it starts it once)"
  run gcloud services enable iam.googleapis.com --project "$PROJECT_ID"
  if probe gcloud iam roles describe "$START_ROLE_ID" --project "$PROJECT_ID"; then
    skip "role $START_ROLE_ID exists"
  else
    run gcloud iam roles create "$START_ROLE_ID" --project "$PROJECT_ID" --stage=GA \
      --title="Edgewise instance schedule: start and stop" \
      --description="For the Compute Engine Service Agent, so an instance schedule can start the VM (ops.sh schedule)" \
      --permissions=compute.instances.start,compute.instances.stop
  fi
  run gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$agent" --role="$role" --condition=None >/dev/null
  ok "$agent may start and stop VMs (role $START_ROLE_ID: compute.instances.start, compute.instances.stop)"
  if probe gcloud compute resource-policies describe "$name" --region "$REGION" --project "$PROJECT_ID"; then
    skip "instance schedule $name exists"
  else
    run gcloud compute resource-policies create instance-schedule "$name" --region "$REGION" --project "$PROJECT_ID" \
      --description="Edgewise go-live $(clock_iso "$go"): start the VM once (ops.sh schedule)" \
      --vm-start-schedule="$cron" --timezone=UTC --end-date="$end"
  fi
  drop_go_live_policies "$name"
  for p in $(attached_policies); do
    [[ "$p" == "$name" ]] && { skip "$name is attached to $VM_NAME"; return 0; }
    [[ "$p" == "$POLICY_PREFIX"* ]] || other+=" $p"
  done
  [[ -z "$other" ]] || warn "$VM_NAME also has:$other. A VM follows one instance schedule; if the next step fails, detach that one."
  run gcloud compute instances add-resource-policies "$VM_NAME" --resource-policies="$name" --zone "$ZONE" --project "$PROJECT_ID"
  ok "instance schedule $name is attached to $VM_NAME"
}

# vm_take_schedule: the VM copies the metadata now, when it is on; otherwise at its next boot.
vm_take_schedule() {
  local state
  step "The VM's side"
  state="$(vm_state)"
  if [[ "$DRY_RUN" != 1 && "$state" != RUNNING ]]; then
    info "$VM_NAME is ${state:-not found}: it takes the schedule from its metadata at its next boot (before idle stop looks)."
    return 0
  fi
  remote "test -x /usr/local/sbin/edgewise-schedule || { echo 'edgewise-schedule is not on the VM yet' >&2; exit 3; }; sudo /usr/local/sbin/edgewise-schedule sync" ||
    die "the metadata is set, but the VM could not take it. Run ./provision.sh (it installs the schedule and takes it), then ./ops.sh schedule status."
  ok "the VM took it: its timers are set"
}

# when_arg <flag> <value>: the value as written back (2026-12-12T02:00:00Z), or stop.
when_arg() {
  clock_norm "$2" 2>/dev/null || die "$1 takes a UTC time like 2026-12-12T02:00:00Z (or 2026-12-12T02:00Z), not '$2'"
}

case "$cmd" in
  status)
    step "VM"
    run gcloud compute instances describe "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" \
      --format='table(name,status,machineType.basename(),networkInterfaces[0].accessConfigs[0].natIP:label=IP)'
    step "Services"
    remote "systemctl is-active edgewise caddy edgewise-healthcheck.timer; echo; systemctl status edgewise --no-pager --lines 0 | sed -n '1,12p'; echo; free -m | sed -n '1,2p'; df -h / | tail -n 1; echo; readlink /opt/edgewise/current; ls -l /var/lib/edgewise/stores | tail -n +2; echo; curl -s -m 5 http://127.0.0.1:$APP_PORT/health; echo; if systemctl is-enabled --quiet edgewise-runner 2>/dev/null; then printf 'compare runner: %s ' \"\$(systemctl is-active edgewise-runner)\"; curl -s -m 5 http://127.0.0.1:$RUNNER_PORT/api/compare/health; echo; fi; printf 'idle stop: %s (%s)\n' \"\$(systemctl is-active edgewise-idle-stop.timer)\" \"\$(sudo grep '^IDLE_MIN=' /etc/edgewise/idle-stop.conf 2>/dev/null)\"; if test -x /usr/local/sbin/edgewise-schedule; then sudo /usr/local/sbin/edgewise-schedule status; fi"
    step "From here"
    if [[ "$DRY_RUN" == 1 ]]; then
      info "[dry-run] would ask https://$DOMAIN/health$([[ "$RUNNER" == on ]] && echo " and https://$DOMAIN/api/compare/status")"
      exit 0
    fi
    curl -s -m 10 -o /dev/null -w "https://$DOMAIN/health -> %{http_code}\n" "https://$DOMAIN/health" || true
    if [[ "$RUNNER" == on ]]; then
      curl -s -m 10 -w " <- https://$DOMAIN/api/compare/status\n" -H "Origin: https://edgewise-relate.web.app" \
        "https://$DOMAIN/api/compare/status?probe=ops" || true
    fi
    ;;
  logs)
    which="${1:-edgewise}"; shift || true
    follow=()
    for f in "$@"; do [[ "$f" == -f ]] && follow=(-f); done
    case "$which" in
      edgewise) remote "sudo journalctl -u edgewise -n 200 --no-pager ${follow[*]-}" ;;
      runner) remote "sudo journalctl -u edgewise-runner -n 200 --no-pager ${follow[*]-}" ;;
      caddy) remote "sudo journalctl -u caddy -n 200 --no-pager ${follow[*]-}" ;;
      health) remote "sudo journalctl -t edgewise-health -n 100 --no-pager" ;;
      idle) remote "sudo journalctl -t edgewise-idle -n 50 --no-pager" ;;
      schedule) remote "sudo journalctl -t edgewise-schedule -n 50 --no-pager" ;;
      release) remote "sudo tail -n 100 /var/log/edgewise/releases.log" ;;
      *) die "logs: edgewise, runner, caddy, health, idle, schedule or release" ;;
    esac
    ;;
  ssh)
    build_ssh_flags
    if [[ $# -gt 0 ]]; then remote "$*"; else run gcloud compute ssh "$VM_NAME" "${SSH_FLAGS[@]}"; fi
    ;;
  secret)
    # The value goes from the hidden prompt into gcloud's stdin and nowhere else: not a file, not an
    # argument, not the screen, not the shell history.
    if [[ "$DRY_RUN" == 1 ]]; then
      info "[dry-run] would ask for the key with a hidden prompt and add it as a new version of $SECRET_NAME"
      exit 0
    fi
    [[ -t 0 ]] || die "run this in a terminal: it asks for the key with a hidden prompt"
    read -r -s -p "Paste the API key (nothing is shown) and press Enter: " key
    printf '\n' >&2
    [[ -n "$key" ]] || die "nothing entered"
    printf '%s' "$key" | gcloud secrets versions add "$SECRET_NAME" --data-file=- --project "$PROJECT_ID" >/dev/null
    unset key
    ok "stored as a new version of $SECRET_NAME. If the race server is already running: ./ops.sh ssh sudo systemctl restart edgewise-race"
    info "Old versions stay until you destroy them: gcloud secrets versions list $SECRET_NAME --project $PROJECT_ID"
    ;;
  claude-token)
    # As with the API key: from the hidden prompt into gcloud's stdin and nowhere else.
    need_runner
    if [[ "$DRY_RUN" == 1 ]]; then
      info "[dry-run] would ask for the token with a hidden prompt, add it as a new version of $RUNNER_SECRET_NAME,"
      info "          and restart edgewise-runner on $VM_NAME so it fetches it"
      exit 0
    fi
    [[ -t 0 ]] || die "run this in a terminal: it asks for the token with a hidden prompt"
    info "Make the token on this laptop first:  claude setup-token  (a browser sign-in; it prints the token once)."
    read -r -s -p "Paste the token (nothing is shown) and press Enter: " token
    printf '\n' >&2
    [[ -n "$token" ]] || die "nothing entered"
    [[ "$token" != *[[:space:]]* ]] || { unset token; die "the token has spaces or line breaks in it; copy it again, as one line"; }
    if [[ "$token" != sk-ant-* ]]; then
      confirm "That does not start like a Claude Code token (sk-ant-...). Store it anyway?" || { unset token; die "Nothing was stored."; }
    fi
    printf '%s' "$token" | gcloud secrets versions add "$RUNNER_SECRET_NAME" --data-file=- --project "$PROJECT_ID" >/dev/null
    unset token
    ok "stored as a new version of $RUNNER_SECRET_NAME"
    vm_ssh "sudo systemctl restart edgewise-runner" && ok "the runner restarted with it; ./ops.sh runner check shows whether it is live"
    info "Old versions stay until you destroy them: gcloud secrets versions list $RUNNER_SECRET_NAME --project $PROJECT_ID"
    ;;
  runner)
    need_runner
    sub="${1:-check}"; shift || true
    case "$sub" in
      check | show)
        [[ $# == 0 ]] || die "usage: ./ops.sh runner $sub"
        remote "sudo /usr/local/sbin/edgewise-runner-ctl $sub" ;;
      once)
        [[ $# == 1 ]] || die 'usage: ./ops.sh runner once "QUESTION"'
        q="$1"
        ((${#q} >= 3 && ${#q} <= 300)) || die "a question is 3 to 300 characters"
        info "One real run: both sides use the Claude plan, like a visitor's run (the day's caps do not apply)."
        remote "sudo /usr/local/sbin/edgewise-runner-ctl once $(printf '%q' "$q")" ;;
      set | unset)
        [[ $# == 1 ]] || die "usage: ./ops.sh runner set NAME=VALUE  or  ./ops.sh runner unset NAME"
        [[ "$1" =~ ^EDGEWISE_RUNNER_[A-Z_]+(=[A-Za-z0-9._:/,@+-]*)?$ ]] ||
          die "a setting is EDGEWISE_RUNNER_NAME=VALUE, the value made of letters, digits and . _ : / , @ + -"
        remote "sudo /usr/local/sbin/edgewise-runner-ctl $sub $1" ;;
      restart)
        remote "sudo systemctl restart edgewise-runner && systemctl is-active edgewise-runner" ;;
      *) die "runner: check, once, show, set, unset or restart" ;;
    esac
    ;;
  idle-stop)
    sub="${1:-status}"
    case "$sub" in
      on)
        minutes="${2:-}"
        if ! [[ "$minutes" =~ ^[0-9]+$ ]] || ((minutes < 5)); then die "usage: ./ops.sh idle-stop on MINUTES (at least 5)"; fi
        remote "printf '# Minutes with no visitor before the VM stops itself. 0: never. Change with ./ops.sh idle-stop.\nIDLE_MIN=$minutes\n' | sudo tee /etc/edgewise/idle-stop.conf >/dev/null && sudo systemctl enable --now edgewise-idle-stop.timer"
        ok "idle stop is on: the VM stops by itself after $minutes minutes with no visitor and no SSH session"
        info "While it is stopped the site plays the example run. ./ops.sh start brings it back; ./ops.sh idle-stop off ends it."
        ;;
      off)
        remote "printf '# Minutes with no visitor before the VM stops itself. 0: never. Change with ./ops.sh idle-stop.\nIDLE_MIN=0\n' | sudo tee /etc/edgewise/idle-stop.conf >/dev/null && sudo systemctl disable --now edgewise-idle-stop.timer"
        ok "idle stop is off: the VM stays on until ./ops.sh stop"
        ;;
      status)
        remote "printf 'timer %s, ' \"\$(systemctl is-active edgewise-idle-stop.timer)\"; sudo grep '^IDLE_MIN=' /etc/edgewise/idle-stop.conf" ;;
      *) die "idle-stop: on MINUTES, off or status" ;;
    esac
    ;;
  schedule)
    sub="${1:-status}"; shift || true
    case "$sub" in
      set)
        go="" stop="" given=0
        while [[ $# -gt 0 ]]; do
          case "$1" in
            --go-live) [[ $# -ge 2 ]] || die "--go-live takes a UTC time"; go="$(when_arg --go-live "$2")"; given=1; shift 2 ;;
            --go-live=*) go="$(when_arg --go-live "${1#*=}")"; given=1; shift ;;
            --stop-at) [[ $# -ge 2 ]] || die "--stop-at takes a UTC time"; stop="$(when_arg --stop-at "$2")"; given=1; shift 2 ;;
            --stop-at=*) stop="$(when_arg --stop-at "${1#*=}")"; given=1; shift ;;
            *) die "usage: ./ops.sh schedule set [--go-live <UTC>] [--stop-at <UTC>]" ;;
          esac
        done
        if ((given == 0)); then
          # No flag: the settings (GO_LIVE_AT, STOP_AT in local.env or the environment).
          [[ -n "$GO_LIVE_AT" ]] && go="$(when_arg GO_LIVE_AT "$GO_LIVE_AT")"
          [[ -n "$STOP_AT" ]] && stop="$(when_arg STOP_AT "$STOP_AT")"
          [[ -n "$go$stop" ]] || die "usage: ./ops.sh schedule set [--go-live <UTC>] [--stop-at <UTC>], e.g. --go-live 2026-12-12T02:00:00Z"
        fi
        now="$(clock_now)"
        if [[ -n "$go" ]]; then
          (($(clock_parse "$go") > now)) || die "--go-live $go is not in the future (now: $(clock_iso "$now"))"
          # Google is asked to start the VM $START_EARLY_MIN minutes early; that has to be ahead of now too.
          (($(clock_parse "$go") - START_EARLY_MIN * 60 - 300 > now)) ||
            die "--go-live $go is less than $((START_EARLY_MIN + 5)) minutes away, too soon for Google's start. For now: ./ops.sh start and ./ops.sh idle-stop off"
        fi
        if [[ -n "$stop" ]]; then
          (($(clock_parse "$stop") > now)) || die "--stop-at $stop is not in the future (now: $(clock_iso "$now"))"
        fi
        schedule_now
        eff_go="${go:-$CUR_GO}" eff_stop="${stop:-$CUR_STOP}"
        if [[ -n "$eff_go" && -n "$eff_stop" ]] && (($(clock_parse "$eff_stop") <= $(clock_parse "$eff_go"))); then
          die "stop-at $eff_stop is not after go-live $eff_go$([[ -z "$go" ]] && echo " (the go-live already set)")$([[ -z "$stop" ]] && echo " (the stop-at already set)")"
        fi

        step "The plan for $VM_NAME ($PROJECT_ID): UTC, Pacific, Central"
        when_line "now" "$(clock_iso "$now")"
        go_note="" stop_note=""
        if [[ -n "$go" ]]; then go_note="(new) idle stop off for good, on 24/7"; elif [[ -n "$eff_go" ]]; then go_note="(kept)"; fi
        if [[ -n "$stop" ]]; then stop_note="(new) powers off; disk and IP kept"; elif [[ -n "$eff_stop" ]]; then stop_note="(kept)"; fi
        when_line "go-live" "$eff_go" "$go_note"
        when_line "stop-at" "$eff_stop" "$stop_note"
        info "until go-live: idle stop as it is now (./ops.sh idle-stop status)"
        cost_lines "$eff_go" "$eff_stop"

        step "The VM's metadata (the times the VM reads, also while it is stopped)"
        meta=""
        [[ -n "$go" ]] && meta="$META_GO=$go"
        [[ -n "$stop" ]] && meta="${meta:+$meta,}$META_STOP=$stop"
        run gcloud compute instances add-metadata "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" --metadata="$meta"
        ok "set: $meta"
        if [[ -n "$go" ]]; then google_start "$(clock_parse "$go")"; fi
        vm_take_schedule
        ;;
      clear)
        what="both"
        case "${1:-}" in
          "") ;;
          --go-live) what=go ;;
          --stop-at) what=stop ;;
          *) die "usage: ./ops.sh schedule clear [--go-live|--stop-at]" ;;
        esac
        [[ $# -le 1 ]] || die "usage: ./ops.sh schedule clear [--go-live|--stop-at]"
        keys=""
        [[ "$what" != stop ]] && keys="$META_GO"
        [[ "$what" != go ]] && keys="${keys:+$keys,}$META_STOP"
        case "$what" in both) step "Clear go-live and stop-at" ;; go) step "Clear go-live" ;; *) step "Clear stop-at" ;; esac
        run gcloud compute instances remove-metadata "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" --keys="$keys"
        ok "removed from the VM's metadata: $keys"
        if [[ "$what" != stop ]]; then
          drop_go_live_policies
          info "A go-live that already came leaves idle stop off; ./ops.sh idle-stop on 10 turns it back on."
        fi
        vm_take_schedule
        if [[ "$what" != go ]]; then info "With no stop-at, the VM stays on until ./ops.sh stop or idle stop (if it is on)."; fi
        ;;
      status)
        [[ $# == 0 ]] || die "usage: ./ops.sh schedule status"
        schedule_now
        state="$(vm_state)"
        step "Schedule of $VM_NAME ($PROJECT_ID): UTC, Pacific, Central"
        when_line "now" "$(clock_iso "$(clock_now)")"
        when_line "go-live" "$CUR_GO"
        when_line "stop-at" "$CUR_STOP"
        info "$(printf '%-9s %s' "VM" "${state:-unknown}")"
        step "Google's side (the start for go-live)"
        agent="$(start_agent)"
        found=0
        for p in $(attached_policies); do
          [[ "$p" == "$POLICY_PREFIX"* ]] || continue
          found=1
          info "$p: $(capture gcloud compute resource-policies describe "$p" --region "$REGION" --project "$PROJECT_ID" \
            --format='value[separator=" | "](instanceSchedulePolicy.vmStartSchedule.schedule,instanceSchedulePolicy.timeZone,instanceSchedulePolicy.expirationTime,status)')"
        done
        ((found)) || info "no go-live start attached to $VM_NAME"
        bound="$(capture gcloud projects get-iam-policy "$PROJECT_ID" --flatten='bindings[].members' \
          --filter="bindings.role:projects/$PROJECT_ID/roles/$START_ROLE_ID AND bindings.members:$agent" --format='value(bindings.role)')"
        if [[ -n "$bound" ]]; then ok "$agent may start the VM ($START_ROLE_ID)"; else warn "$agent has no $START_ROLE_ID binding: Google's start would fail (./ops.sh schedule set --go-live ... grants it)"; fi
        step "On the VM (its copy, its timers, idle stop)"
        if [[ "$DRY_RUN" == 1 || "$state" == RUNNING ]]; then
          remote "if test -x /usr/local/sbin/edgewise-schedule; then sudo /usr/local/sbin/edgewise-schedule status; else echo 'no schedule on the VM yet (./provision.sh installs it)'; printf 'idle     '; sudo grep '^IDLE_MIN=' /etc/edgewise/idle-stop.conf; fi"
        else
          info "$VM_NAME is ${state:-not found}: stopped by idle stop, the stop-at, or by hand (./ops.sh logs idle after a start)."
        fi
        step "Cost"
        cost_lines "$CUR_GO" "$CUR_STOP"
        ;;
      *) die "schedule: set [--go-live <UTC>] [--stop-at <UTC>], status, or clear [--go-live|--stop-at]" ;;
    esac
    ;;
  stop)
    run gcloud compute instances stop "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID"
    info "Stopped. The disk and the static IP still bill (about \$6.65 a month together); ./ops.sh teardown ends all of it."
    info "While it is stopped the site plays the example run in Compare."
    ;;
  start)
    run gcloud compute instances start "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID"
    info "Started. Caddy and the service come up by themselves; ./ops.sh status shows when."
    ;;
  resize)
    new="${1:?usage: ./ops.sh resize MACHINE_TYPE (for example e2-medium)}"
    confirm "Stop $VM_NAME, make it $new, and start it again? The site is down for about two minutes." || die "Stopped."
    run gcloud compute instances stop "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID"
    run gcloud compute instances set-machine-type "$VM_NAME" --machine-type "$new" --zone "$ZONE" --project "$PROJECT_ID"
    run gcloud compute instances start "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID"
    info "The memory limits in the service were set for the old size. Re-run ./provision.sh to size them for $new."
    info "Cost: see the README's table before leaving it on all month."
    ;;
  teardown)
    whole=0
    [[ "${1:-}" == --project ]] && whole=1
    if [[ "$whole" == 1 ]]; then
      printf 'This DELETES the whole project %s: the VM, disk, IP, secret and budget link. Google keeps a deleted project for 30 days.\n' "$PROJECT_ID" >&2
    else
      printf 'This deletes the VM, its disk and the static IP in %s. The project, budget and secret stay.\n' "$PROJECT_ID" >&2
    fi
    if [[ "$DRY_RUN" != 1 ]]; then
      read -r -p "Type the project id ($PROJECT_ID) to go on: " typed
      [[ "$typed" == "$PROJECT_ID" ]] || die "Not the project id. Nothing was deleted."
    fi
    if [[ "$whole" == 1 ]]; then
      run gcloud projects delete "$PROJECT_ID" --quiet
    else
      run gcloud compute instances update "$VM_NAME" --no-deletion-protection --zone "$ZONE" --project "$PROJECT_ID"
      run gcloud compute instances delete "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" --quiet
      run gcloud compute addresses delete "$ADDRESS_NAME" --region "$REGION" --project "$PROJECT_ID" --quiet
    fi
    info "Remember the DNS record for $DOMAIN: it now points nowhere. Remove it."
    ;;
  cost)
    printf 'https://console.cloud.google.com/billing/%s/reports?project=%s\n' "${BILLING_ACCOUNT:-<billing-account>}" "$PROJECT_ID"
    ;;
  *) die "unknown command $cmd (try ./ops.sh help)" ;;
esac
