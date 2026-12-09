#!/usr/bin/env bash
# ops.sh: day-to-day control of the Edgewise VM.
#
#   ./ops.sh status                 the VM, its address, and what the services say
#   ./ops.sh logs [edgewise|runner|caddy|health|idle|release] [-f]   recent logs (default: edgewise)
#   ./ops.sh ssh [command...]       a shell on the VM (through IAP unless SSH_MODE=open)
#   ./ops.sh secret                 set the race's API key in Secret Manager (hidden prompt)
#   ./ops.sh claude-token           set the compare runner's Claude Code token (from claude setup-token;
#                                   hidden prompt), then restart the runner so it uses it
#   ./ops.sh runner check           what the compare runner has and lacks (prints no secret)
#   ./ops.sh runner once "QUESTION" one real compare run from the VM, steps as they come (uses the plan)
#   ./ops.sh runner show | set NAME=VALUE | unset NAME | restart     its settings, changed by hand
#   ./ops.sh idle-stop on MINUTES | off | status    stop the VM by itself after MINUTES with no visitor
#   ./ops.sh stop                   stop the VM (compute billing stops; disk and IP still cost about $6.65 a month)
#   ./ops.sh start                  start it again (the services come back by themselves)
#   ./ops.sh resize MACHINE_TYPE    change the machine size (stops the VM for about two minutes)
#   ./ops.sh teardown [--project]   delete the VM, disk and IP (and with --project, the whole project)
#   ./ops.sh cost                   the link to this project's cost report in the Google console
#
# Add --dry-run anywhere to see what would run without running it.

set -Eeuo pipefail
# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

args=()
for a in "$@"; do
  if [[ "$a" == --dry-run ]]; then DRY_RUN=1; else args+=("$a"); fi
done
set -- ${args[@]+"${args[@]}"}
cmd="${1:-}"; shift || true

if [[ -z "$cmd" || "$cmd" == -h || "$cmd" == --help || "$cmd" == help ]]; then
  sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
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

case "$cmd" in
  status)
    step "VM"
    run gcloud compute instances describe "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" \
      --format='table(name,status,machineType.basename(),networkInterfaces[0].accessConfigs[0].natIP:label=IP)'
    step "Services"
    remote "systemctl is-active edgewise caddy edgewise-healthcheck.timer; echo; systemctl status edgewise --no-pager --lines 0 | sed -n '1,12p'; echo; free -m | sed -n '1,2p'; df -h / | tail -n 1; echo; readlink /opt/edgewise/current; ls -l /var/lib/edgewise/stores | tail -n +2; echo; curl -s -m 5 http://127.0.0.1:$APP_PORT/health; echo; if systemctl is-enabled --quiet edgewise-runner 2>/dev/null; then printf 'compare runner: %s ' \"\$(systemctl is-active edgewise-runner)\"; curl -s -m 5 http://127.0.0.1:$RUNNER_PORT/api/compare/health; echo; fi; printf 'idle stop: %s (%s)\n' \"\$(systemctl is-active edgewise-idle-stop.timer)\" \"\$(grep '^IDLE_MIN=' /etc/edgewise/idle-stop.conf 2>/dev/null)\""
    step "From here"
    if [[ "$DRY_RUN" == 1 ]]; then
      info "[dry-run] would ask https://$DOMAIN/health$([[ "$RUNNER" == on ]] && echo " and https://$DOMAIN/api/compare/status")"
      exit 0
    fi
    curl -s -m 10 -o /dev/null -w "https://$DOMAIN/health -> %{http_code}\n" "https://$DOMAIN/health" || true
    if [[ "$RUNNER" == on ]]; then
      curl -s -m 10 -w " <- https://$DOMAIN/api/compare/status\n" -H "Origin: https://edgewise-relate.web.app" \
        "https://$DOMAIN/api/compare/status" || true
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
      release) remote "sudo tail -n 100 /var/log/edgewise/releases.log" ;;
      *) die "logs: edgewise, runner, caddy, health, idle or release" ;;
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
        [[ "$minutes" =~ ^[0-9]+$ ]] && ((minutes >= 5)) || die "usage: ./ops.sh idle-stop on MINUTES (at least 5)"
        remote "printf '# Minutes with no visitor before the VM stops itself. 0: never. Change with ./ops.sh idle-stop.\nIDLE_MIN=$minutes\n' | sudo tee /etc/edgewise/idle-stop.conf >/dev/null && sudo systemctl enable --now edgewise-idle-stop.timer"
        ok "idle stop is on: the VM stops by itself after $minutes minutes with no visitor and no SSH session"
        info "While it is stopped the site plays the example run. ./ops.sh start brings it back; ./ops.sh idle-stop off ends it."
        ;;
      off)
        remote "printf '# Minutes with no visitor before the VM stops itself. 0: never. Change with ./ops.sh idle-stop.\nIDLE_MIN=0\n' | sudo tee /etc/edgewise/idle-stop.conf >/dev/null && sudo systemctl disable --now edgewise-idle-stop.timer"
        ok "idle stop is off: the VM stays on until ./ops.sh stop"
        ;;
      status)
        remote "printf 'timer %s, ' \"\$(systemctl is-active edgewise-idle-stop.timer)\"; grep '^IDLE_MIN=' /etc/edgewise/idle-stop.conf" ;;
      *) die "idle-stop: on MINUTES, off or status" ;;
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
