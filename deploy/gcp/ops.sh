#!/usr/bin/env bash
# ops.sh: day-to-day control of the Edgewise VM.
#
#   ./ops.sh status                 the VM, its address, and what the services say
#   ./ops.sh logs [edgewise|caddy|health|release] [-f]   recent logs (default: edgewise)
#   ./ops.sh ssh [command...]       a shell on the VM (through IAP unless SSH_MODE=open)
#   ./ops.sh secret                 set the race's API key in Secret Manager (hidden prompt)
#   ./ops.sh stop                   stop the VM (compute billing stops; disk and IP still cost about $7 a month)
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
  sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
fi
if [[ "$DRY_RUN" != 1 ]]; then require_login; fi

case "$cmd" in
  status)
    step "VM"
    gcloud compute instances describe "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" \
      --format='table(name,status,machineType.basename(),networkInterfaces[0].accessConfigs[0].natIP:label=IP)'
    step "Services"
    vm_ssh "systemctl is-active edgewise caddy edgewise-healthcheck.timer; echo; systemctl status edgewise --no-pager --lines 0 | sed -n '1,12p'; echo; free -m | sed -n '1,2p'; df -h / | tail -n 1; echo; readlink /opt/edgewise/current; ls -l /var/lib/edgewise/stores | tail -n +2; echo; curl -s -m 5 http://127.0.0.1:$APP_PORT/health; echo"
    step "From here"
    curl -s -m 10 -o /dev/null -w "https://$DOMAIN/health -> %{http_code}\n" "https://$DOMAIN/health" || true
    ;;
  logs)
    which="${1:-edgewise}"; shift || true
    follow=()
    for f in "$@"; do [[ "$f" == -f ]] && follow=(-f); done
    case "$which" in
      edgewise) vm_ssh "sudo journalctl -u edgewise -n 200 --no-pager ${follow[*]-}" ;;
      caddy) vm_ssh "sudo journalctl -u caddy -n 200 --no-pager ${follow[*]-}" ;;
      health) vm_ssh "sudo journalctl -t edgewise-health -n 100 --no-pager" ;;
      release) vm_ssh "sudo tail -n 100 /var/log/edgewise/releases.log" ;;
      *) die "logs: edgewise, caddy, health or release" ;;
    esac
    ;;
  ssh)
    build_ssh_flags
    if [[ $# -gt 0 ]]; then vm_ssh "$*"; else exec gcloud compute ssh "$VM_NAME" "${SSH_FLAGS[@]}"; fi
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
  stop)
    run gcloud compute instances stop "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID"
    info "Stopped. The disk and the static IP still bill (about \$7 a month together); ./ops.sh teardown ends all of it."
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
