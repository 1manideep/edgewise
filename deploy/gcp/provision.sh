#!/usr/bin/env bash
# provision.sh: set the VM up (Python 3.13, Caddy with automatic HTTPS, the services, limits, and with
# RUNNER=on the compare runner: Claude Code, Relate, its service and route), once.
#
# It copies deploy/gcp/vm/ to the VM and runs vm/provision.sh there as root. Safe to run again: every
# step on the VM is idempotent, and re-running is how a change to the units or the Caddyfile goes live.
# It installs no application code (./update.sh does that).
#
#   ./provision.sh             do it
#   ./provision.sh --dry-run   show what would be sent and run, change nothing
#
# Run it after create.sh, and after the DNS record exists: Caddy asks Let's Encrypt for the certificate
# as soon as it starts, and that only works once edgewise-api.manideep.info points at the VM.

set -Eeuo pipefail
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -h | --help) sed -n '2,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option $arg" ;;
  esac
done
check_runner_settings

step "Provision $VM_NAME ($PROJECT_ID, $ZONE) for $DOMAIN"
if [[ "$RUNNER" == on ]]; then
  info "compare runner on: Claude Code $CLAUDE_CODE_VERSION ($CLAUDE_CODE_METHOD), Relate $RELATE_VERSION, port $RUNNER_PORT"
  info "idle stop: $([[ "$IDLE_STOP_MIN" == 0 ]] && echo off || echo "after $IDLE_STOP_MIN idle minutes (first provision only; then ./ops.sh idle-stop)")"
else
  info "compare runner off"
fi
if [[ "$LIVE" == on ]]; then
  info "live service on: port $LIVE_PORT; Caddy sends it /api/brief*, /api/fence*, /api/live/* and /mcp/*"
else
  info "live service off: /mcp/* stays on the relay"
fi
if [[ "$DRY_RUN" != 1 ]]; then
  require_login
  status="$(gcloud compute instances describe "$VM_NAME" --zone "$ZONE" --project "$PROJECT_ID" --format='value(status)' 2>/dev/null || true)"
  [[ "$status" == RUNNING ]] || die "VM $VM_NAME is not running (status: ${status:-not found}). Run ./create.sh first."

  # DNS: warn, do not stop. Caddy retries on its own, but the certificate waits for the record.
  ip="$(gcloud compute addresses describe "$ADDRESS_NAME" --region "$REGION" --project "$PROJECT_ID" --format='value(address)' 2>/dev/null || true)"
  seen="$(dig +short A "$DOMAIN" 2>/dev/null | tail -n 1 || true)"
  if [[ -n "$ip" && "$seen" != "$ip" ]]; then
    warn "$DOMAIN resolves to '${seen:-nothing}', not $ip. Caddy will start, but the certificate waits until the record is right."
  else
    ok "$DOMAIN resolves to $ip"
  fi
fi

bundle="$(mktemp -d)"
trap 'rm -rf "$bundle"' EXIT
# COPYFILE_DISABLE: macOS tar would otherwise add a ._ file of extended attributes beside each script.
COPYFILE_DISABLE=1 tar -czf "$bundle/vm.tar.gz" -C "$GCP_DIR" vm
info "sending $(du -h "$bundle/vm.tar.gz" | cut -f1) to the VM"

if [[ "$DRY_RUN" == 1 ]]; then
  printf '  [dry-run] copy vm.tar.gz to %s, then run vm/provision.sh as root there\n' "$VM_NAME" >&2
  exit 0
fi

vm_scp "$bundle/vm.tar.gz" "/tmp/edgewise-vm.tar.gz"
# The values go in by name on the command line; none of them is a secret (check_runner_settings holds the
# runner's to plain values).
settings="DOMAIN='$DOMAIN' ACME_EMAIL='$ACME_EMAIL' APP_PORT='$APP_PORT' SECRET_NAME='$SECRET_NAME' SWAP_MB='$SWAP_MB'"
settings+=" RUNNER='$RUNNER' RUNNER_PORT='$RUNNER_PORT' RUNNER_SECRET_NAME='$RUNNER_SECRET_NAME' RUNNER_ORIGINS='$RUNNER_ORIGINS'"
settings+=" IDLE_STOP_MIN='$IDLE_STOP_MIN' CLAUDE_CODE_VERSION='$CLAUDE_CODE_VERSION' CLAUDE_CODE_METHOD='$CLAUDE_CODE_METHOD'"
settings+=" RELATE_VERSION='$RELATE_VERSION' LIVE='$LIVE' LIVE_PORT='$LIVE_PORT' LIVE_ORIGINS='$LIVE_ORIGINS'"
vm_ssh "set -e; rm -rf /tmp/edgewise-vm && mkdir /tmp/edgewise-vm && tar -xzf /tmp/edgewise-vm.tar.gz -C /tmp/edgewise-vm && sudo env $settings bash /tmp/edgewise-vm/vm/provision.sh && rm -rf /tmp/edgewise-vm /tmp/edgewise-vm.tar.gz"
ok "the VM is provisioned"
info "Next:  ./update.sh --store demo=<path to the demo store>"
if [[ "$RUNNER" == on ]]; then info "Then:  ./ops.sh claude-token   (MANI; the token from  claude setup-token)"; fi
