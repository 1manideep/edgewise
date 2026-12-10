#!/usr/bin/env bash
# Tests for the deploy scripts that need no cloud account and no VM:
#   - syntax of every script (bash -n), and shellcheck when it is installed
#   - create.sh against a fake gcloud: a dry run touches nothing; a real run creates each resource once;
#     a second run creates nothing; every call targets the demo project and no other
#   - the firewall opens only 80, 443 and SSH; SSH is not open to the world unless asked for
#   - update.sh --dry-run packages exactly the files the service reads, and nothing from bench/ or data/
#   - ops.sh and provision.sh --dry-run run to the end without a login
#   - the compare runner's VM side, on this computer with stand-ins: idle stop, the Relate and Claude Code
#     installers (signature, checksum, version pins, the switch), edgewise-runner-ctl, the unit and the route
#   - idle stop counts only real use (SSH, a compare run, the site's browsers on /api/compare/* and on the
#     Ask box's routes), never scanners, health checks or /mcp/*, and never stops from 30 minutes before
#     go-live on
#   - the schedule: vm/edgewise-schedule before, at and after go-live and stop-at, at boot, with the
#     metadata cleared, moved or unreachable; ./ops.sh schedule set, status and clear against the fake gcloud
# The release logic on the VM side (swap, health check, rollback) is tested by test-release.sh.
#
#   deploy/gcp/tests/run-tests.sh
#   EDGEWISE_PYTHON=<the repository's virtualenv python> deploy/gcp/tests/run-tests.sh
#       also checks edgewise-runner-ctl set against the runner's real settings code (skipped without it)

set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GCP="$(cd "$HERE/.." && pwd)"
REPO="$(cd "$GCP/../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

pass=0 fail=0
check() {  # check <description> <command...>
  local what="$1"; shift
  if "$@" >/dev/null 2>&1; then pass=$((pass + 1)); printf '  ok    %s\n' "$what"; else fail=$((fail + 1)); printf '  FAIL  %s\n' "$what"; fi
}
has() { grep -qE -- "$1" "$2"; }
hasf() { grep -qF -- "$1" "$2"; }
lacks() { ! grep -qE -- "$1" "$2"; }
lines() { wc -l <"$1" | tr -d ' '; }
# age <file> <minutes>: set a file's modification time that many minutes back
age() { python3 -c 'import os, sys, time; t = time.time() - int(sys.argv[2]) * 60; os.utime(sys.argv[1], (t, t))' "$1" "$2"; }
VM_SCRIPTS=("$GCP"/vm/*.sh "$GCP"/vm/edgewise-healthcheck "$GCP"/vm/edgewise-idle-stop "$GCP"/vm/edgewise-runner-ctl
  "$GCP"/vm/edgewise-schedule)

echo "== syntax"
for f in "$GCP"/*.sh "${VM_SCRIPTS[@]}" "$HERE"/*.sh "$HERE/fake-gcloud"; do
  check "bash -n $(basename "$f")" bash -n "$f"
done
if command -v shellcheck >/dev/null 2>&1; then
  check "shellcheck" shellcheck -x --shell=bash "$GCP"/*.sh "${VM_SCRIPTS[@]}" "$HERE"/*.sh
else
  echo "  skip  shellcheck is not installed (brew install shellcheck)"
fi
check "python helper compiles" python3 -c "import ast,sys; ast.parse(open('$GCP/vm/edgewise-fetch-secret').read())"
check "the secret helper writes a root-only file and never prints the value" python3 "$HERE/test-fetch-secret.py"

# The fake gcloud goes first on PATH, so no call in these tests can reach Google.
export PATH="$HERE/fakebin:$PATH"
mkdir -p "$HERE/fakebin"
ln -sf "$HERE/fake-gcloud" "$HERE/fakebin/gcloud"
trap 'rm -rf "$WORK"; rm -rf "$HERE/fakebin"' EXIT
export FAKE_STATE="$WORK/state"
export ASSUME_YES=1

echo "== create.sh --dry-run"
out="$WORK/dry.out"
FAKE_STATE="$WORK/dry-state" "$GCP/create.sh" --dry-run >"$out" 2>&1 || true
check "dry run exits 0" env FAKE_STATE="$WORK/dry-state" "$GCP/create.sh" --dry-run
check "dry run called gcloud never" test ! -e "$WORK/dry-state/calls.log"
for what in "projects create edgewise-demo" "billing projects link" "billing budgets create" "iam service-accounts create" \
  "secrets create" "firewall-rules create edgewise-allow-web" "firewall-rules create edgewise-allow-ssh" \
  "addresses create" "instances create edgewise"; do
  check "plan shows: $what" has "$what" "$out"
done
check "plan: budget is 30USD" has "budget-amount=30USD" "$out"
check "plan: region us-central1" has "us-central1" "$out"
check "plan: web ports are tcp:80,tcp:443 only" has "rules=tcp:80.?,tcp:443 " "$out"
check "plan: ssh from the IAP range, not the world" has "source-ranges=35.235.240.0/20" "$out"
check "plan: VM has the dedicated service account" has "service-account edgewise-vm@edgewise-demo" "$out"
check "plan: the small VM (Dec 9): e2-standard-2" has "--machine-type e2-standard-2 " "$out"
check "plan: 30 GB balanced persistent disk" has "--boot-disk-size 30GB --boot-disk-type pd-balanced " "$out"
check "plan: zone us-central1-f" has "--zone us-central1-f " "$out"
check "plan: the compare runner's token slot" has "secrets create edgewise-claude-token " "$out"
check "plan: the VM may read the token slot" has "secrets add-iam-policy-binding edgewise-claude-token --member=serviceAccount:edgewise-vm@edgewise-demo" "$out"
check "plan: idle stop is off" has "idle stop +off" "$out"
check "plan: never sets a default project" lacks "set-as-default" "$out"

echo "== create.sh against the fake gcloud"
rm -rf "$FAKE_STATE"
BILLING_ACCOUNT=AAAA-BBBB-CCCC "$GCP/create.sh" --yes >"$WORK/run1.out" 2>&1 || { cat "$WORK/run1.out"; }
check "first run succeeds" has "The cloud side is ready" "$WORK/run1.out"
for r in "projects:edgewise-demo" "compute_instances:edgewise" "compute_addresses:edgewise-ip" "compute_networks:edgewise-net" \
  "compute_firewall-rules:edgewise-allow-web" "compute_firewall-rules:edgewise-allow-ssh" "secrets:edgewise-api-key" \
  "secrets:edgewise-claude-token" "iam_service-accounts:edgewise-vm"; do
  check "created $r" test -f "$FAKE_STATE/res-$r"
done
check "budget created" test -f "$FAKE_STATE/budget"
check "billing linked" test -f "$FAKE_STATE/billing-edgewise-demo"
check "every call targeted edgewise-demo" lacks "^project=(UNSET|(gen-lang|[^e]))" "$FAKE_STATE/calls.log"
check "no call named another project" lacks "gen-lang-client" "$FAKE_STATE/calls.log"
check "the VM's account may read the token slot, that role only" has "secrets add-iam-policy-binding edgewise-claude-token --member=serviceAccount:edgewise-vm@edgewise-demo.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor --project edgewise-demo --condition=None$" "$FAKE_STATE/calls.log"
check "no token value goes to Secret Manager here (Mani adds it by hand)" lacks "secrets versions add" "$FAKE_STATE/calls.log"
check "the end lists Mani's token steps" has "claude setup-token" "$WORK/run1.out"

: >"$FAKE_STATE/calls.log"
BILLING_ACCOUNT=AAAA-BBBB-CCCC "$GCP/create.sh" --yes >"$WORK/run2.out" 2>&1 || true
check "second run succeeds" has "The cloud side is ready" "$WORK/run2.out"
check "second run creates nothing" lacks " create " "$FAKE_STATE/calls.log"
check "second run says skip for the VM" has "skip +VM edgewise exists" "$WORK/run2.out"

rm -rf "$FAKE_STATE"
RUNNER=off BILLING_ACCOUNT=AAAA-BBBB-CCCC "$GCP/create.sh" --yes >"$WORK/run-off.out" 2>&1 || cat "$WORK/run-off.out"
check "RUNNER=off: runs through" has "The cloud side is ready" "$WORK/run-off.out"
check "RUNNER=off: no token slot" test ! -e "$FAKE_STATE/res-secrets:edgewise-claude-token"
check "RUNNER=off: no token steps at the end" lacks "claude setup-token" "$WORK/run-off.out"

echo "== the runner's settings are held to plain values (lib.sh), before anything runs"
refused() {  # refused <NAME=value>: create.sh stops on it, and says which setting
  if env "$1" "$GCP/create.sh" --dry-run >"$WORK/refused.out" 2>&1; then return 1; fi
  grep -q "${1%%=*}" "$WORK/refused.out"
}
for bad in "RUNNER=maybe" "RUNNER_PORT=8820" "RUNNER_PORT=80" "RUNNER_SECRET_NAME=bad name" "IDLE_STOP_MIN=3" \
  "IDLE_STOP_MIN=ten" "CLAUDE_CODE_VERSION=latest" "CLAUDE_CODE_METHOD=brew" "RELATE_VERSION=1.5.0" \
  "RUNNER_ORIGINS=http://plain.example" "RUNNER_ORIGINS=https://a.example/path" "RUNNER_ORIGINS=https://a.example,x';y"; do
  check "refused: $bad" refused "$bad"
done
check "accepted: two https origins, one with a port" env RUNNER_ORIGINS=https://a.example,https://b.example:8443 "$GCP/create.sh" --dry-run
check "accepted: idle stop after 20 minutes" env IDLE_STOP_MIN=20 "$GCP/create.sh" --dry-run
check "accepted: the native installer" env CLAUDE_CODE_METHOD=native "$GCP/create.sh" --dry-run

echo "== create.sh guards"
rm -rf "$FAKE_STATE"; mkdir -p "$FAKE_STATE"; echo "billingAccounts/OTHER" >"$FAKE_STATE/billing-edgewise-demo"; touch "$FAKE_STATE/res-projects:edgewise-demo"
check "refuses to re-link a project to a different billing account" bash -c "! BILLING_ACCOUNT=AAAA-BBBB-CCCC '$GCP/create.sh' --yes"
check "bad SSH_MODE is refused" bash -c "! SSH_MODE=wide BILLING_ACCOUNT=x '$GCP/create.sh' --dry-run"
SSH_MODE=open "$GCP/create.sh" --dry-run >"$WORK/open.out" 2>&1 || true
check "SSH_MODE=open is the only way to world-open SSH" has "source-ranges=0.0.0.0/0" "$WORK/open.out"

echo "== update.sh --dry-run packages the right files"
store="$WORK/demo.rl"; head -c 4096 /dev/zero >"$store"
"$GCP/update.sh" --dry-run --store "demo=$store" >"$WORK/upd.out" 2>&1 || true
check "dry run names the demo store" has "store demo" "$WORK/upd.out"
check "update refuses a bad store name" bash -c "! '$GCP/update.sh' --dry-run --store 'Demo Store=$store'"
check "update refuses a missing store file" bash -c "! '$GCP/update.sh' --dry-run --store 'demo=$WORK/nope.rl'"
tar_list="$WORK/tar.list"
paths=(src scopes pyproject.toml LICENSE edgewise.schema.toml pawl.schema.toml world-v2.schema.toml deploy/gcp/demo-links.toml)
git -C "$GCP/../.." archive --format=tar HEAD -- "${paths[@]}" | tar -t >"$tar_list"
check "archive holds the source" has "^src/edgewise/relay/service.py$" "$tar_list"
check "archive holds the v2 scopes" has "^scopes/v2/claude.toml$" "$tar_list"
check "archive holds the demo links" has "^deploy/gcp/demo-links.toml$" "$tar_list"
check "archive holds the v2 schema" has "^world-v2.schema.toml$" "$tar_list"
check "archive has nothing from bench/" lacks "^bench/" "$tar_list"
check "archive has no store" lacks "\\.rl$" "$tar_list"
check "archive has no env or key file" lacks "(\\.env|key|secret|\\.pem)$" "$tar_list"
check "update.sh lists the same paths" bash -c "grep -q 'SOURCE_PATHS=(src scopes pyproject.toml LICENSE edgewise.schema.toml pawl.schema.toml world-v2.schema.toml deploy/gcp/demo-links.toml)' '$GCP/update.sh'"

echo "== update.sh and provision.sh end to end against the fake gcloud (ssh and scp are recorded, not run)"
rm -rf "$FAKE_STATE"; mkdir -p "$FAKE_STATE"
touch "$FAKE_STATE/res-compute_instances:edgewise" "$FAKE_STATE/res-compute_addresses:edgewise-ip"
"$GCP/update.sh" --no-public-check --store "demo=$store" >"$WORK/upd-real.out" 2>&1 || cat "$WORK/upd-real.out"
check "update.sh runs through" has "the VM is on .* and healthy" "$WORK/upd-real.out"
check "it copied release.sh, the source and the store" bash -c "grep -c 'compute scp' '$FAKE_STATE/calls.log' | grep -q '^3$'"
check "it ran the release as root with the checksums" has "sudo bash '/home/tester/edgewise-upload/[^']+/release.sh' '--id'" "$FAKE_STATE/calls.log"
check "the store is passed with its checksum" has "--store' 'demo=/home/tester/edgewise-upload/[^']+/store-demo.rl:[0-9a-f]{64}'" "$FAKE_STATE/calls.log"
check "every ssh went through the IAP tunnel" bash -c "! grep 'compute ssh' '$FAKE_STATE/calls.log' | grep -qv tunnel-through-iap"
"$GCP/update.sh" --rollback >"$WORK/rb.out" 2>&1 || true
check "rollback asks the VM to roll back" has "edgewise-release --rollback" "$FAKE_STATE/calls.log"
"$GCP/update.sh" --rollback --rollback-store demo >/dev/null 2>&1 || true
check "store rollback names the store" has "rollback-store demo" "$FAKE_STATE/calls.log"
"$GCP/provision.sh" >"$WORK/prov.out" 2>&1 || cat "$WORK/prov.out"
check "provision.sh runs through" has "the VM is provisioned" "$WORK/prov.out"
check "provision passes the domain and nothing secret" has "DOMAIN='edgewise-api.manideep.info'" "$FAKE_STATE/calls.log"
check "provision passes the runner's settings by name" hasf "RUNNER='on' RUNNER_PORT='8840' RUNNER_SECRET_NAME='edgewise-claude-token' RUNNER_ORIGINS='' IDLE_STOP_MIN='0' CLAUDE_CODE_VERSION='2.1.340' CLAUDE_CODE_METHOD='npm' RELATE_VERSION='v1.6.0'" "$FAKE_STATE/calls.log"
check "no secret value ever appears in a gcloud call" bash -c "! grep -E 'sk-ant|api[_-]?key=|OAUTH_TOKEN=' '$FAKE_STATE/calls.log'"
tar -tzf "$FAKE_STATE/scp/vm.tar.gz" >"$WORK/vm.list" 2>/dev/null || : >"$WORK/vm.list"
for f in provision.sh install-relate.sh relate-allowed-signers install-claude-code.sh edgewise-runner.service.tmpl \
  runner.caddy edgewise-runner-ctl edgewise-idle-stop edgewise-idle-stop.service edgewise-idle-stop.timer \
  edgewise-healthcheck release.sh edgewise-fetch-secret Caddyfile.tmpl edgewise-clock.sh edgewise-schedule \
  edgewise-go-live.service edgewise-stop-at.service edgewise-schedule-boot.service edgewise-live.service.tmpl live.caddy; do
  check "the bundle sent to the VM holds vm/$f" has "^vm/$f\$" "$WORK/vm.list"
done
check "the bundle has no macOS ._ files" lacks "/\\._" "$WORK/vm.list"

# The public check after a release, with a stand-in curl (nothing leaves this computer).
mkdir -p "$WORK/curlbin"
cat >"$WORK/curlbin/curl" <<EOF
#!/usr/bin/env bash
url="\${*: -1}"
case "\$url" in
  */api/compare/health) cat "$WORK/compare-health" ;;
  */api/live/health)
    out=/dev/stdout prev=""
    for a in "\$@"; do [[ "\$prev" == -o ]] && out="\$a"; prev="\$a"; done
    cat "$WORK/live-health" >"\$out"
    cat "$WORK/live-code" ;;
  *) for a in "\$@"; do [[ "\$a" == "%{http_code}" ]] && printf 200; done ;;
esac
exit 0
EOF
chmod +x "$WORK/curlbin/curl"
printf '{"ok":true,"live":true}' >"$WORK/compare-health"
printf '{"ok": true, "ready": true, "world": "v2"}' >"$WORK/live-health"; printf 200 >"$WORK/live-code"
PATH="$WORK/curlbin:$PATH" "$GCP/update.sh" --store "demo=$store" >"$WORK/upd-live.out" 2>&1 || cat "$WORK/upd-live.out"
check "after a release: says the runner is live, with the page's base URL" hasf "the compare runner is live: https://edgewise-api.manideep.info/api/compare" "$WORK/upd-live.out"
printf '{"ok":true,"live":false}' >"$WORK/compare-health"
PATH="$WORK/curlbin:$PATH" "$GCP/update.sh" --store "demo=$store" >"$WORK/upd-wait.out" 2>&1 || cat "$WORK/upd-wait.out"
check "after a release: a runner that is not live yet is a warning, with where to look" has "answers but is not live yet.*runner check" "$WORK/upd-wait.out"

echo "== ops.sh and provision.sh --dry-run"
check "ops stop --dry-run" "$GCP/ops.sh" stop --dry-run
check "ops teardown --dry-run" "$GCP/ops.sh" teardown --dry-run
check "ops secret --dry-run" "$GCP/ops.sh" secret --dry-run
check "provision --dry-run" "$GCP/provision.sh" --dry-run

echo "== ops.sh: the compare runner, its token, idle stop"
rm -rf "$FAKE_STATE"; mkdir -p "$FAKE_STATE"
for args in "status" "logs runner" "logs idle" "ssh" "claude-token" "runner check" "runner show" "runner once Who-owns-launch" \
  "runner set EDGEWISE_RUNNER_DAILY_RUNS=40" "runner unset EDGEWISE_RUNNER_DAILY_RUNS" "runner restart" \
  "idle-stop on 20" "idle-stop off" "idle-stop status"; do
  # shellcheck disable=SC2086
  check "ops $args --dry-run" "$GCP/ops.sh" $args --dry-run
done
check "those dry runs called gcloud never" test ! -e "$FAKE_STATE/calls.log"
q="Who owns the \"launch\" doc; touch $WORK/pwned"
"$GCP/ops.sh" runner once "$q" --dry-run 2>"$WORK/once.out" || true
once_line="$(sed -n 's/^  \[dry-run\] on edgewise: //p' "$WORK/once.out")"
one_argument() { (eval "set -- $once_line" && [[ $# == 4 && "$3" == once && "$4" == "$q" ]]); }
check "runner once: the question reaches the VM as one quoted argument" one_argument
check "runner once: nothing in the question runs" test ! -e "$WORK/pwned"
check "runner once refuses a two-letter question" bash -c "! '$GCP/ops.sh' runner once hi --dry-run"
check "runner set refuses shell characters in a value" bash -c "! '$GCP/ops.sh' runner set 'EDGEWISE_RUNNER_MODEL=x;y' --dry-run"
check "runner set refuses a name outside EDGEWISE_RUNNER_*" bash -c "! '$GCP/ops.sh' runner set PATH=/tmp --dry-run"
check "idle-stop refuses fewer than 5 minutes" bash -c "! '$GCP/ops.sh' idle-stop on 3 --dry-run"
check "runner commands say so when RUNNER=off" bash -c "RUNNER=off '$GCP/ops.sh' runner check --dry-run 2>&1 | grep -q 'RUNNER=off'"
"$GCP/ops.sh" runner once "Who owns launch?" >/dev/null 2>&1 || true
check "runner once runs the helper on the VM, through IAP" has "compute ssh edgewise .*--tunnel-through-iap.*edgewise-runner-ctl once Who\\\\ owns\\\\ launch\\\\?" "$FAKE_STATE/calls.log"
"$GCP/ops.sh" idle-stop on 25 >/dev/null 2>&1 || true
check "idle-stop on writes the minutes and starts the timer" has "IDLE_MIN=25.*enable --now edgewise-idle-stop.timer" "$FAKE_STATE/calls.log"
"$GCP/ops.sh" idle-stop off >/dev/null 2>&1 || true
check "idle-stop off writes 0 and stops the timer" has "IDLE_MIN=0.*disable --now edgewise-idle-stop.timer" "$FAKE_STATE/calls.log"
: >"$FAKE_STATE/calls.log"
check "claude-token asks at a hidden prompt: with no terminal it refuses" bash -c "! '$GCP/ops.sh' claude-token </dev/null"
check "and stores nothing" lacks "secrets versions add" "$FAKE_STATE/calls.log"

# A stand-in for date: "now" is FAKE_NOW when it is set; every other use goes to the real date.
mkdir -p "$WORK/datebin"
cat >"$WORK/datebin/date" <<'EOF'
#!/usr/bin/env bash
if [[ -n "${FAKE_NOW:-}" && ( "$*" == "-u +%s" || "$*" == "+%s" ) ]]; then echo "$FAKE_NOW"; exit 0; fi
exec /bin/date "$@"
EOF
chmod +x "$WORK/datebin/date"
# shellcheck source-path=SCRIPTDIR
# shellcheck source=../vm/edgewise-clock.sh
source "$GCP/vm/edgewise-clock.sh"
REAL_NOW="$(/bin/date -u +%s)"

echo "== idle stop (vm/edgewise-idle-stop): only real use keeps the VM on (stand-ins for date, who, sshd, poweroff)"
I="$WORK/idle"; mkdir -p "$I"
idle() {  # idle: run the check on this folder's files; then  stopped  says whether it powered off
  rm -f "$I/stopped"
  PATH="$WORK/datebin:$PATH" IDLE_CONF="$I/conf" IDLE_SCHEDULE="$I/schedule.conf" IDLE_UPTIME_FILE="$I/uptime" \
    IDLE_ACCESS_LOGS="$I/access.log $I/access-*.log" IDLE_RUN_FILES="$I/day.json $I/usage.json" \
    IDLE_RUNNER_ENV="$I/runner.env $I/runner.local.env" IDLE_DEPLOY_ENV="$I/deploy.env" IDLE_WHO="cat $I/who" IDLE_SSH_SESSIONS="cat $I/sessions" \
    IDLE_PYTHON="${IDLE_PY:-python3}" IDLE_POWEROFF="touch $I/stopped" IDLE_LOG="$I/log.sh" \
    EDGEWISE_CLOCK_LIB="${CLOCK_LIB:-$GCP/vm/edgewise-clock.sh}" bash "$GCP/vm/edgewise-idle-stop"
}
printf '#!/bin/sh\necho "$*" >>"%s/journal"\n' "$I" >"$I/log.sh"; chmod +x "$I/log.sh"
stopped() { test -e "$I/stopped"; }
kept() { test ! -e "$I/stopped"; }
idle_scene() {  # the VM up 2 hours, nobody on it, the last log line and run 30 minutes ago; IDLE_MIN as given
  printf 'IDLE_MIN=%s\n' "$1" >"$I/conf"; echo "7200.12 300.40" >"$I/uptime"; : >"$I/who"; : >"$I/sessions"
  rm -f "$I"/access-*.log "$I/schedule.conf" "$I/runner.local.env" "$I/journal"
  printf 'EDGEWISE_RUNNER_HOST=127.0.0.1\nEDGEWISE_RUNNER_ALLOWED_ORIGINS=\n' >"$I/runner.env"
  printf 'DOMAIN=edgewise-api.manideep.info\nAPP_PORT=8820\nLIVE_PORT=8850\nLIVE_ORIGINS=\n' >"$I/deploy.env"
  : >"$I/access.log"; : >"$I/day.json"; : >"$I/usage.json"
  logline 30 GET /api/compare/status https://edgewise-relate.web.app >>"$I/access.log"
  age "$I/access.log" 30; age "$I/day.json" 30; age "$I/usage.json" 30
  unset FAKE_NOW IDLE_PY CLOCK_LIB
}
# logline <minutes ago> <method> <uri> <origin or -> [status]: one line as Caddy's access log writes it
# (Caddyfile.tmpl's filter: JSON, no address, no headers, no q; runner.caddy and live.caddy add the origin).
logline() {
  python3 -c '
import json, sys, time
m, method, uri, origin = sys.argv[1:5]
e = {"level": "info", "ts": time.time() - float(m) * 60, "logger": "http.log.access.log0", "msg": "handled request",
     "request": {"proto": "HTTP/2.0", "method": method, "host": "edgewise-api.manideep.info", "uri": uri,
                 "tls": {"resumed": False, "version": 772}},
     "bytes_read": 0, "user_id": "", "duration": 0.004, "size": 120, "status": int(sys.argv[5]) if len(sys.argv) > 5 else 200}
if origin != "-":
    e["origin"] = origin
print(json.dumps(e))' "$@"
}
SITE=https://edgewise-relate.web.app
idle_scene 0; idle; check "off (0): never stops" kept
idle_scene 20; idle; check "20 minutes, nobody for 30: stops" stopped
idle_scene 3; idle; check "a value under 5 minutes is ignored" kept
idle_scene 20; printf "IDLE_MIN=\$(touch %s/ran)\n" "$I" >"$I/conf"; idle; check "the setting file is read, never run" bash -c "test ! -e '$I/ran' && test ! -e '$I/stopped'"
idle_scene 20; rm -f "$I/access.log" "$I/day.json" "$I/usage.json"; idle; check "no activity files at all, idle long enough: stops" stopped
idle_scene 20; echo "600.00 10.00" >"$I/uptime"; idle; check "booted 10 minutes ago: stays on (first-boot grace)" kept
idle_scene 20; echo "1300.00 10.00" >"$I/uptime"; idle; check "booted 21 minutes ago, nobody since: stops" stopped

# Scanners and crawlers: every line a moment ago, none of it a visitor.
idle_scene 20
{ logline 1 GET /.env -; logline 1 GET /wp-login.php - 404; logline 1 POST /xmlrpc.php - 404; logline 1 GET / -
  logline 1 GET /api/compare/status -; logline 1 POST /api/compare/stream - 403; logline 1 POST /api/compare/run - 403
  logline 1 GET /api/compare/status ""; logline 1 GET /api/compare/status https://evil.example
  logline 1 POST /api/compare/stream https://edgewise-relate.web.app.evil.example 403
  logline 1 GET /api/compare/../../etc/passwd "$SITE" 404; logline 1 GET /api/compare/.git/config "$SITE" 404
  logline 1 GET /api/compare/stream "$SITE" 405; logline 1 GET "/v/scoped/" "$SITE"; logline 1 GET /api/compareX/status "$SITE" 404
} >>"$I/access.log"
idle; check "scanner-only traffic a moment ago (any path, no or a foreign origin): stops" stopped
idle_scene 20
for _ in 1 2 3; do { logline 0 GET /api/compare/health -; logline 0 GET /api/compare/health "$SITE"; logline 0 GET /health -; } >>"$I/access.log"; done
idle; check "health checks only (ours, through Caddy, with or without an origin): stops" stopped
idle_scene 20; logline 0 GET "/api/compare/status?probe=ops" "$SITE" >>"$I/access.log"; idle
check "./ops.sh status's own probe (?probe=ops): stops" stopped
check "ops.sh status marks its probe so" hasf '/api/compare/status?probe=ops' "$GCP/ops.sh"

# Real use.
idle_scene 20; logline 1 GET /api/compare/status "$SITE" >>"$I/access.log"; idle; check "a browser on the site asked status a minute ago: stays on" kept
idle_scene 20; logline 2 POST /api/compare/stream "$SITE" >>"$I/access.log"; idle; check "a browser's compare stream two minutes ago: stays on" kept
idle_scene 20; logline 2 POST /api/compare/stream "$SITE" 429 >>"$I/access.log"; idle; check "  even one the runner refused (429: that visitor's cap)" kept
idle_scene 20; logline 3 POST /api/compare/run "$SITE" >>"$I/access.log"; idle; check "a browser's plain compare run: stays on" kept
idle_scene 20; logline 1 OPTIONS /api/compare/stream "$SITE" 204 >>"$I/access.log"; idle; check "a browser's CORS preflight from the site: stays on" kept
idle_scene 20; logline 1 GET /api/compare/status "$SITE/" >>"$I/access.log"; idle; check "  the origin with a trailing slash is the same origin" kept
idle_scene 20; logline 25 POST /api/compare/stream "$SITE" >>"$I/access.log"; logline 0 GET /.env - >>"$I/access.log"; idle
check "a visitor 25 minutes ago, scanners since: stops" stopped
idle_scene 20; printf 'EDGEWISE_RUNNER_ALLOWED_ORIGINS=https://edgewise.example,https://b.example:8443\n' >>"$I/runner.env"
logline 1 POST /api/compare/stream https://b.example:8443 >>"$I/access.log"; idle; check "a browser on an origin added with RUNNER_ORIGINS: stays on" kept
idle_scene 20; printf 'EDGEWISE_RUNNER_ALLOWED_ORIGINS=https://late.example\n' >"$I/runner.local.env"
logline 1 GET /api/compare/status https://late.example >>"$I/access.log"; idle; check "  or with ./ops.sh runner set (runner.local.env): stays on" kept
idle_scene 20; printf "EDGEWISE_RUNNER_ALLOWED_ORIGINS=\$(touch %s/ran)\n" "$I" >"$I/runner.local.env"; idle
check "  the runner's settings files are read, never run" bash -c "test ! -e '$I/ran' && test -e '$I/stopped'"
# The Ask box: the live service's routes (live.caddy logs the origin there too).
ASK=https://edgewise.manideep.info
idle_scene 20; logline 1 GET "/api/brief?lang=en" "$ASK" >>"$I/access.log"; idle
check "an Ask from the site a minute ago (GET /api/brief, the question already dropped by Caddy): stays on" kept
idle_scene 20; logline 1 GET /api/brief "$SITE" >>"$I/access.log"; idle; check "  the same from the site's other name" kept
idle_scene 20; logline 1 OPTIONS /api/brief https://edgewise-relate.firebaseapp.com 204 >>"$I/access.log"; idle
check "  its CORS preflight, from the third name: stays on" kept
idle_scene 20; logline 2 GET /api/brief "$ASK" 429 >>"$I/access.log"; idle; check "  even an Ask the service refused (429: that visitor's cap)" kept
idle_scene 20; logline 3 GET /api/fence "$ASK" >>"$I/access.log"; idle; check "the fence counts from the site (GET /api/fence): stays on" kept
idle_scene 20; logline 3 GET "/api/fence/receipts?after=12" "$ASK" >>"$I/access.log"; idle; check "  the receipts feed (/api/fence/receipts): stays on" kept
idle_scene 20; logline 3 GET /api/brief/runs/r-Ab_cD-012345 "$ASK" >>"$I/access.log"; idle; check "  a run's receipt (/api/brief/runs/<id>): stays on" kept
idle_scene 20; logline 25 GET /api/brief "$ASK" >>"$I/access.log"; logline 0 GET /api/live/health - >>"$I/access.log"; idle
check "an Ask 25 minutes ago, only health checks since: stops" stopped
idle_scene 20
{ for o in https://evil.example https://edgewise.manideep.info.evil.example http://edgewise.manideep.info null "" -; do
    logline 1 GET "/api/brief?lang=en" "$o"; logline 1 OPTIONS /api/brief "$o" 204; logline 1 GET /api/fence "$o"
    logline 1 GET /api/brief/runs/r-Ab_cD-012345 "$o" 404; done
} >>"$I/access.log"
idle; check "Asks, fence calls and receipts from a foreign origin, or with none: stops" stopped
idle_scene 20; for o in "$ASK" "$SITE" -; do logline 0 GET /api/live/health "$o" >>"$I/access.log"; done; idle
check "/api/live/health, even from the site (the health checks): stops" stopped
idle_scene 20
{ for o in - "$ASK" https://evil.example; do
    logline 0 POST /mcp/scoped "$o"; logline 0 GET /mcp/scoped "$o" 405; logline 0 OPTIONS /mcp/scoped "$o" 204; logline 0 POST /mcp/scoped "$o" 429
    logline 0 POST /mcp/open "$o" 410; logline 0 GET /mcp/open "$o" 410; logline 0 POST /mcp/open "$o" 429; done
} >>"$I/access.log"
idle; check "/mcp/scoped, and the retired /mcp/open (410), from anywhere, the site's origin too (a scanner could send it): stops" stopped
idle_scene 20
{ for u in /api/brief/ /api/briefs /api/brief/runs /api/brief/runs/ /api/brief/runs/r-1/x /api/brief/runs/../../etc/passwd \
    /api/brief/runs/r%2F1 /api/fence/ /api/fencex /api/fence/receipts/1 /api/live/ /api/brief/../fence /API/BRIEF; do
    logline 0 GET "$u" "$ASK" 404; done
  logline 0 POST "/api/brief?lang=en" "$ASK" 405; logline 0 DELETE /api/fence "$ASK" 405; logline 0 PUT /api/brief/runs/r-1 "$ASK" 405
} >>"$I/access.log"
idle; check "paths and methods near the Ask box's (a trailing slash, another segment, POST): stops" stopped
idle_scene 20; { logline 0 GET /api/compare/status "$ASK"; logline 0 POST /api/compare/stream "$ASK"; } >>"$I/access.log"; idle
check "each service's origins for its own routes only: the runner's routes from a live-only origin stop" stopped
idle_scene 20; printf 'LIVE_ORIGINS=https://edgewise.example,https://b.example:8443\n' >>"$I/deploy.env"
logline 1 GET /api/brief https://b.example:8443 >>"$I/access.log"; idle; check "an Ask from an origin added with LIVE_ORIGINS (deploy.env): stays on" kept
idle_scene 20; printf 'LIVE_ORIGINS=https://b.example:8443\n' >>"$I/deploy.env"
logline 1 GET /api/compare/status https://b.example:8443 >>"$I/access.log"; idle; check "  and that origin does not count on the runner's routes" stopped
idle_scene 20; printf 'EDGEWISE_RUNNER_ALLOWED_ORIGINS=https://r.example\n' >"$I/runner.local.env"
logline 1 GET /api/brief https://r.example >>"$I/access.log"; idle; check "  nor a runner-only origin on the Ask box's" stopped
idle_scene 20; printf "LIVE_ORIGINS=\$(touch %s/ran)\n" "$I" >>"$I/deploy.env"; logline 1 GET /api/brief "$ASK" >>"$I/access.log"; idle
check "  deploy.env is read, never run (a line holding shell runs nothing, and the site still counts)" bash -c "test ! -e '$I/ran' && test ! -e '$I/stopped'"
idle_scene 20; rm -f "$I/deploy.env"; logline 1 GET /api/brief "$ASK" >>"$I/access.log"; idle
check "  no deploy.env at all: the live service's own three still count" kept
idle_scene 20; printf 'LIVE_ORIGINS=https://localhost,http://localhost:5173,http://127.0.0.1:8000,https://[::1]:8443,https://dev.localhost\n' >>"$I/deploy.env"
printf 'EDGEWISE_RUNNER_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:8000\n' >"$I/runner.local.env"
{ for o in https://localhost http://localhost:5173 http://127.0.0.1:8000 'https://[::1]:8443' https://dev.localhost; do
    logline 1 GET /api/brief "$o"; logline 1 GET /api/fence "$o"; logline 1 GET /api/compare/status "$o"; done
} >>"$I/access.log"
idle; check "a page on localhost or 127.0.0.1 never counts, even when listed in either service's origins: stops" stopped
idle_scene 20; python3 -c '
import json, sys, time
now = time.time()
with open(sys.argv[1], "a", encoding="utf-8") as f:
    for uri in ("/api/brief?", "/api/brief??", "/api/brief?&&==&", "/api/brief?lang=%ZZ%", "/api/brief?x= \u0000퟿",
                "/api/brief?" + "a=b&" * 20000, "/api/brief#frag?x", "/api/brief?q", "?", "", "/api/fence?x=1?y=2"):
        f.write(json.dumps({"ts": now, "request": {"method": "GET", "uri": uri}, "origin": "https://evil.example"}) + "\n")' "$I/access.log"
idle; check "URIs with odd queries (empty, doubled, bad escapes, control signs, 80 KB): parsed, a foreign origin stops" stopped
check "  and it did not complain about the log" bash -c "! grep -q 'could not read' '$I/journal' 2>/dev/null"
python3 -c '
import json, sys, time
with open(sys.argv[1], "a", encoding="utf-8") as f:
    f.write(json.dumps({"ts": time.time() - 60, "request": {"method": "GET", "uri": "/api/brief??&=%ZZ &lang=en"}, "origin": "https://edgewise.manideep.info"}) + "\n")' "$I/access.log"
idle; check "  the same odd query from the site counts: stays on" kept
idle_scene 20; logline 1 GET /api/compare/status "$SITE" >"$I/access-2026-12-09T10-00-00.000.log"; logline 0 GET /.env - >>"$I/access.log"; idle
check "a visitor's line in the file Caddy just rolled: stays on" kept
idle_scene 20; logline 4 POST /api/compare/stream "$SITE" >>"$I/access.log"
python3 -c '
import json, sys, time
with open(sys.argv[1], "a") as f:
    for i in range(3000):
        f.write(json.dumps({"ts": time.time() - 60, "request": {"method": "GET", "uri": "/wp-admin/%d" % i}, "status": 404}) + "\n")' "$I/access.log"
idle; check "a visitor 4 minutes ago under 3,000 newer scanner lines: stays on" kept
idle_scene 20; python3 -c '
import json, sys, time
now = time.time()
with open(sys.argv[1], "ab") as f:
    f.write(b"not json at all\n{\"ts\": \n\x00\xff\xfe binary\n[1, 2, 3]\n\"a string\"\n{}\n")
    f.write(json.dumps({"ts": "yesterday", "request": {"method": "GET", "uri": "/api/compare/status"}, "origin": "https://edgewise-relate.web.app"}).encode() + b"\n")
    f.write(json.dumps({"ts": True, "request": {"method": "GET", "uri": "/api/compare/status"}, "origin": "https://edgewise-relate.web.app"}).encode() + b"\n")
    f.write(json.dumps({"ts": now, "request": "GET /api/compare/status", "origin": "https://edgewise-relate.web.app"}).encode() + b"\n")
    f.write(json.dumps({"ts": now, "request": {"method": 7, "uri": None}, "origin": 9}).encode() + b"\n")
    f.write(json.dumps({"ts": now, "request": {"method": "GET", "uri": "/api/compare/status"}, "origin": ["x"]}).encode() + b"\n")
    f.write(b"{" * 100000 + b"\n")
    f.write(b"{\"ts\": 1e400, \"request\": {}}\n")' "$I/access.log"
idle; check "malformed lines only (garbage, binary, wrong types, a huge line): no crash, stops" stopped
check "  and it did not complain about the log" bash -c "! grep -q 'could not read' '$I/journal' 2>/dev/null"
logline 2 GET /api/compare/status "$SITE" >>"$I/access.log"
python3 -c 'import sys; open(sys.argv[1], "ab").write(b"\xff garbage after the visitor\n{ broken\n")' "$I/access.log"
idle; check "  a visitor's line among malformed ones still counts: stays on" kept
idle_scene 20; python3 -c '
import json, sys
from datetime import datetime, timedelta, timezone
t = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
print(json.dumps({"ts": t, "request": {"method": "POST", "uri": "/api/compare/stream"}, "origin": "https://edgewise-relate.web.app"}))' >>"$I/access.log"
idle; check "a visitor's line with an ISO 8601 time (another time_format): stays on" kept
idle_scene 20; logline 1 GET /api/compare/status "$SITE" >>"$I/access.log"; IDLE_PY=false idle
check "a log reader that fails: stays on, and says so" bash -c "test ! -e '$I/stopped' && grep -q 'could not read the access log: staying on' '$I/journal'"
idle_scene 20; IDLE_PY=/nonexistent/python idle; check "no python at all: stays on" kept

idle_scene 20; : >"$I/day.json"; idle; check "a compare run admitted a moment ago (day file): stays on" kept
idle_scene 20; : >"$I/usage.json"; idle; check "a compare run reporting usage a moment ago (usage file): stays on" kept
idle_scene 20; echo "mani pts/0 2026-12-09 10:00" >"$I/who"; idle; check "someone logged in over SSH (who): stays on" kept
idle_scene 20; echo "4242" >"$I/sessions"; idle; check "an SSH session with no terminal (a release, an ops.sh command): stays on" kept
sessions_re="$(sed -n "s/.*pgrep -f '\\([^']*\\)'.*/\\1/p" "$GCP/vm/edgewise-idle-stop")"
check "the session pattern: sshd and sshd-session user sessions, with or without a terminal" bash -c "
  for l in 'sshd: mani@pts/0' 'sshd: mani_example_com@notty' 'sshd-session: mani@notty' 'sshd-session: mani@pts/1'; do
    printf '%s\n' \"\$l\" | grep -qE '$sessions_re' || exit 1; done"
check "  and not the listener or the privileged half" bash -c "
  for l in 'sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups' 'sshd-session: mani [priv]' 'sshd: mani [priv]' '/usr/sbin/sshd -D'; do
    printf '%s\n' \"\$l\" | grep -qE '$sessions_re' && exit 1; done; exit 0"

# The schedule: from 30 minutes before go-live on, idle stop never stops the VM.
go_scene() {  # go_scene <go-live epoch> <now epoch>: idle for 30 minutes, the schedule as given
  idle_scene 10; printf 'GO_LIVE_AT=%s\nSTOP_AT=\n' "$(clock_iso "$1")" >"$I/schedule.conf"; export FAKE_NOW="$2"
}
G=$((REAL_NOW + 2 * 3600))
go_scene "$G" "$REAL_NOW"; idle; check "go-live in 2 hours, idle: stops (idle stop works until then)" stopped
go_scene "$G" $((G - 31 * 60)); idle; check "31 minutes before go-live: stops" stopped
go_scene "$G" $((G - 29 * 60)); idle; check "29 minutes before go-live (Google's early start): stays on" kept
go_scene "$G" $((G - 1)); idle; check "1 second before go-live: stays on" kept
go_scene "$G" "$G"; idle; check "at go-live: stays on" kept
go_scene "$G" $((G + 3 * 86400)); idle; check "3 days after go-live, idle all along: stays on" kept
go_scene "$G" $((G + 60)); printf 'IDLE_MIN=5\n' >"$I/conf"; echo "400.00 1.00" >"$I/uptime"; idle
check "a boot after go-live, idle stop still on by mistake: stays on" kept
idle_scene 10; printf 'GO_LIVE_AT=next friday\n' >"$I/schedule.conf"; idle
check "a GO_LIVE_AT it cannot read: stays on, and says so" bash -c "test ! -e '$I/stopped' && grep -q 'not a UTC time' '$I/journal'"
go_scene "$G" "$REAL_NOW"; CLOCK_LIB=/nonexistent idle
check "go-live set but the clock library missing: stays on" kept
idle_scene 10; printf 'GO_LIVE_AT=\nSTOP_AT=2030-01-01T00:00:00Z\n' >"$I/schedule.conf"; idle
check "a schedule with only a stop-at: idle stop works as before" stopped
check "the timer looks every minute, from 5 minutes after boot" bash -c "grep -q '^OnUnitActiveSec=1min$' '$GCP/vm/edgewise-idle-stop.timer' && grep -q '^OnBootSec=5min$' '$GCP/vm/edgewise-idle-stop.timer'"
check "provision writes the idle setting only once, and turns the timer on only at 5 minutes or more" bash -c "grep -qF 'if [[ ! -f /etc/edgewise/idle-stop.conf ]]; then' '$GCP/vm/provision.sh' && grep -qF '((\${idle_min:-0} >= 5))' '$GCP/vm/provision.sh'"
check "runner.caddy logs the calling page's origin on /api/compare/* (and Caddy keeps no headers)" bash -c "grep -qF 'log_append origin {http.request.header.Origin}' '$GCP/vm/runner.caddy' && grep -qF 'request>headers delete' '$GCP/vm/Caddyfile.tmpl'"
check "the idle check counts the runner's endpoints only, and its default origin is the runner's" bash -c "
  grep -qF 'SITE_ORIGIN=\"https://edgewise-relate.web.app\"' '$GCP/vm/edgewise-idle-stop' &&
  grep -qF 'SITE_ORIGINS: Final = (\"https://edgewise-relate.web.app\",)' '$REPO/src/edgewise/runner/config.py' &&
  for r in status stream run; do grep -qF \"Route(\\\"/api/compare/\$r\\\"\" '$REPO/src/edgewise/runner/app.py' || exit 1; done"
check "live.caddy logs the calling page's origin on its routes, and nothing else" bash -c "
  sed -n '/^handle @edgewise_live {/,/^}/p' '$GCP/vm/live.caddy' | grep -qxF \$'\\tlog_append origin {http.request.header.Origin}' &&
  [[ \$(grep -v '^#' '$GCP/vm/live.caddy' | grep -c log_append) == 1 ]]"
check "the idle check counts the live service's page routes, with its own three origins" bash -c "
  grep -qF 'LIVE_SITE_ORIGINS=\"https://edgewise.manideep.info,https://edgewise-relate.web.app,https://edgewise-relate.firebaseapp.com\"' '$GCP/vm/edgewise-idle-stop' &&
  grep -qF '(\"/api/brief\", \"/api/fence\", \"/api/fence/receipts\")' '$GCP/vm/edgewise-idle-stop' &&
  ! grep -E '\"/(mcp|api/live)' '$GCP/vm/edgewise-idle-stop'"
check "  and those three are the live service's own (SITE_ORIGINS in runner/live.py)" python3 -c "
import re
idle = re.search(r'^LIVE_SITE_ORIGINS=\"([^\"]*)\"', open('$GCP/vm/edgewise-idle-stop').read(), re.M).group(1).split(',')
src = open('$REPO/src/edgewise/runner/live.py').read()
block = re.search(r'SITE_ORIGINS: Final = \((.*?)\)', src, re.S).group(1)
assert idle == re.findall(r'\"([^\"]+)\"', block), (idle, block)
"
# deploy.env as provision writes it, read by idle stop: provision's own lines, run with stand-in paths.
PD="$WORK/prov-deploy-env"; mkdir -p "$PD"
sed -n '/^cat >\/etc\/edgewise\/deploy.env <<EOF$/,/^EOF$/p' "$GCP/vm/provision.sh" | sed "s|/etc/edgewise/deploy.env|$PD/deploy.env|" >"$PD/write.sh"
sed -n '/^# The extra origins go into/,/^done$/p' "$GCP/vm/provision.sh" >"$PD/check.sh"
prov_origins() {  # prov_origins <LIVE_ORIGINS>: provision's check of the value, then its deploy.env
  rm -f "$PD/deploy.env"
  env DOMAIN=edgewise-api.manideep.info APP_PORT=8820 SECRET_NAME=edgewise-api-key RUNNER_PORT=8840 LIVE_PORT=8850 \
    LIVE_ORIGINS="$1" bash -c ". '$PD/check.sh' && . '$PD/write.sh'" >"$PD/out" 2>&1 || true
}
prov_origins https://x.example:8443
check "provision writes LIVE_ORIGINS into deploy.env, beside what release.sh reads" bash -c "
  [[ -s '$PD/write.sh' && -s '$PD/check.sh' ]] && grep -qx 'LIVE_ORIGINS=https://x.example:8443' '$PD/deploy.env' &&
  grep -qx 'LIVE_PORT=8850' '$PD/deploy.env'"
idle_scene 20; cp "$PD/deploy.env" "$I/deploy.env"; logline 1 GET /api/brief https://x.example:8443 >>"$I/access.log"; idle
check "  and idle stop counts an Ask from that origin: stays on" kept
for bad in 'https://a.example https://b.example' 'https://a.example,https://b.example;touch x' "https://a.example\$(touch $PD/ran)" 'http://a.example'; do
  prov_origins "$bad"
  check "  provision refuses LIVE_ORIGINS='${bad//$PD/...}' before writing anything" bash -c "test ! -e '$PD/deploy.env' && test ! -e '$PD/ran'"
done
prov_origins 'https://a.example,'
check "  and accepts what the laptop accepts (a trailing comma)" grep -qx 'LIVE_ORIGINS=https://a.example,' "$PD/deploy.env"

echo "== the schedule on the VM (vm/edgewise-schedule; stand-ins for date, systemctl, curl to the metadata server, poweroff)"
V="$WORK/sched"; mkdir -p "$V/bin" "$V/units" "$V/meta" "$V/enabled"
cat >"$V/bin/systemctl" <<EOF
#!/usr/bin/env bash
echo "\$*" >>"$V/systemctl.log"
case "\$1" in
  is-enabled) [[ "\$2" == --quiet ]] && shift; test -e "$V/enabled/\$2" && { echo enabled; exit 0; }; echo disabled; exit 1 ;;
  is-active) test -e "$V/enabled/\$2" && { echo active; exit 0; }; echo inactive; exit 3 ;;
  enable) [[ "\$2" == --now ]] && shift; touch "$V/enabled/\$2" ;;
  disable) [[ "\$2" == --now ]] && shift; rm -f "$V/enabled/\$2" ;;
esac
exit 0
EOF
# The metadata server: a file in meta/ is a set key; meta-down makes it unreachable.
cat >"$V/bin/curl" <<EOF
#!/usr/bin/env bash
out="" url=""
while [[ \$# -gt 0 ]]; do case "\$1" in -o) out="\$2"; shift 2 ;; -w|-m|-H) shift 2 ;; http*) url="\$1"; shift ;; *) shift ;; esac; done
echo "\$url" >>"$V/curl.log"
if [[ -e "$V/meta-down" ]]; then printf 000; exit 7; fi
key="\${url##*/}"
if [[ -f "$V/meta/\$key" ]]; then cp "$V/meta/\$key" "\$out"; printf 200; else printf 404; fi
EOF
printf '#!/bin/sh\necho "$*" >>"%s/journal"\n' "$V" >"$V/bin/log"
chmod +x "$V/bin/systemctl" "$V/bin/curl" "$V/bin/log"
sched() {
  rm -f "$V/off"
  PATH="$WORK/datebin:$PATH" SCHEDULE_CONF="$V/schedule.conf" IDLE_CONF="$V/idle-stop.conf" SCHEDULE_UNIT_DIR="$V/units" \
    SYSTEMCTL="$V/bin/systemctl" POWEROFF="touch $V/off" LOG="$V/bin/log" METADATA_URL="http://metadata.test/attrs" \
    CURL="$V/bin/curl" EDGEWISE_CLOCK_LIB="$GCP/vm/edgewise-clock.sh" SCHEDULE_RETRIES=1 \
    bash "$GCP/vm/edgewise-schedule" "$@" >"$V/out" 2>&1
}
off() { test -e "$V/off"; }
on() { test ! -e "$V/off"; }
v_scene() {  # v_scene <go-live or -> <stop-at or ->: the metadata as given, nothing on the VM yet, idle stop on at 10
  rm -rf "$V/meta" "$V/units" "$V/enabled" "$V/schedule.conf" "$V/meta-down" "$V/journal" "$V/systemctl.log"
  mkdir -p "$V/meta" "$V/units" "$V/enabled"
  [[ "$1" != - ]] && printf '%s' "$1" >"$V/meta/edgewise-go-live-at"
  [[ "$2" != - ]] && printf '%s' "$2" >"$V/meta/edgewise-stop-at"
  printf 'IDLE_MIN=10\n' >"$V/idle-stop.conf"; touch "$V/enabled/edgewise-idle-stop.timer"
}
GO=2026-12-12T02:00:00Z STOP=2026-12-17T08:00:00Z
GOE="$(clock_parse "$GO")" STOPE="$(clock_parse "$STOP")"
export FAKE_NOW=$((GOE - 2 * 86400))
v_scene "$GO" "$STOP"; sched sync
check "sync: the times come from the metadata into schedule.conf" bash -c "grep -qx 'GO_LIVE_AT=$GO' '$V/schedule.conf' && grep -qx 'STOP_AT=$STOP' '$V/schedule.conf'"
check "  a go-live timer at that instant, in UTC" has '^OnCalendar=2026-12-12 02:00:00 UTC$' "$V/units/edgewise-go-live.timer"
check "  a stop-at timer at that instant, in UTC" has '^OnCalendar=2026-12-17 08:00:00 UTC$' "$V/units/edgewise-stop-at.timer"
persistent_timers() {  # both timers: persistent, to the second, running their own service, enabled with timers
  local t f
  for t in go-live stop-at; do
    f="$V/units/edgewise-$t.timer"
    grep -qx 'Persistent=true' "$f" && grep -qx 'AccuracySec=1s' "$f" && grep -qx "Unit=edgewise-$t.service" "$f" &&
      grep -qx 'WantedBy=timers.target' "$f" || return 1
  done
}
check "  both persistent (a boot after the instant fires them), to the second" persistent_timers
check "  both enabled, after a daemon-reload" bash -c "test -e '$V/enabled/edgewise-go-live.timer' && test -e '$V/enabled/edgewise-stop-at.timer' && grep -qx daemon-reload '$V/systemctl.log'"
check "  idle stop untouched before go-live" bash -c "grep -qx IDLE_MIN=10 '$V/idle-stop.conf' && test -e '$V/enabled/edgewise-idle-stop.timer'"
check "  the metadata server asked with its header, at the instance attributes" bash -c "grep -qx 'http://metadata.test/attrs/edgewise-go-live-at' '$V/curl.log'"
: >"$V/systemctl.log"; sched sync
check "sync again, nothing changed: no daemon-reload" lacks daemon-reload "$V/systemctl.log"
sched go-live
check "before go-live, the go-live timer firing (a moved time): nothing done" bash -c "grep -qx IDLE_MIN=10 '$V/idle-stop.conf' && test -e '$V/enabled/edgewise-idle-stop.timer' && grep -q 'has not come: nothing done' '$V/journal'"
FAKE_NOW="$GOE" sched go-live
check "at go-live: IDLE_MIN=0 and the idle timer disabled, for good" bash -c "grep -qx IDLE_MIN=0 '$V/idle-stop.conf' && test ! -e '$V/enabled/edgewise-idle-stop.timer' && grep -q 'disable --now edgewise-idle-stop.timer' '$V/systemctl.log'"
check "  and it says so in the journal" has "go-live $GO has come: idle stop is off for good" "$V/journal"
n="$(grep -c 'has come' "$V/journal")"; FAKE_NOW=$((GOE + 60)) sched go-live
check "  a second time: nothing more (quiet)" test "$(grep -c 'has come' "$V/journal")" -eq "$n"
v_scene "$GO" "$STOP"; FAKE_NOW=$((GOE + 3600)) sched boot
check "a boot after go-live (the VM was stopped at the instant): idle stop off" bash -c "grep -qx IDLE_MIN=0 '$V/idle-stop.conf' && test ! -e '$V/enabled/edgewise-idle-stop.timer'"
check "  and stays on (stop-at not yet)" on
v_scene "$GO" "$STOP"; FAKE_NOW=$((GOE - 600)) sched boot
check "a boot 10 minutes before go-live (Google's early start): idle stop as it was, VM on" bash -c "grep -qx IDLE_MIN=10 '$V/idle-stop.conf' && test ! -e '$V/off'"
v_scene "$GO" "$STOP"; sched sync; FAKE_NOW=$((STOPE - 1)) sched stop-at
check "1 second before stop-at, the stop-at timer firing: no power off" on
FAKE_NOW="$STOPE" sched stop-at
check "at stop-at: powers off" off
check "  and says how to run again" has "stop-at $STOP has come: powering off.*schedule clear --stop-at" "$V/journal"
v_scene "$GO" "$STOP"; sched sync; FAKE_NOW=$((STOPE + 86400)) sched boot
check "a boot after stop-at: powers off again" off
check "  (and go-live, long past, leaves idle stop off)" bash -c "grep -qx IDLE_MIN=0 '$V/idle-stop.conf'"
v_scene "$GO" "$STOP"; sched sync; rm -f "$V/meta/edgewise-stop-at"; FAKE_NOW=$((STOPE + 86400)) sched boot
check "a boot after stop-at, with stop-at cleared (./ops.sh schedule clear --stop-at while stopped): stays on" on
check "  the copy and the timer are gone" bash -c "grep -qx 'STOP_AT=' '$V/schedule.conf' && test ! -e '$V/units/edgewise-stop-at.timer' && test ! -e '$V/enabled/edgewise-stop-at.timer'"
v_scene "$GO" "$STOP"; sched sync; printf '2026-12-20T08:00:00Z' >"$V/meta/edgewise-stop-at"; FAKE_NOW=$((STOPE + 60)) sched boot
check "a boot after stop-at, with stop-at moved later: stays on" on
check "  the timer moves with it" has '^OnCalendar=2026-12-20 08:00:00 UTC$' "$V/units/edgewise-stop-at.timer"
FAKE_NOW="$(clock_parse 2026-12-20T08:00:00Z)" sched stop-at
check "  and powers off at the new time" off
v_scene "$GO" "$STOP"; sched sync; touch "$V/meta-down"; rm -f "$V/meta/edgewise-stop-at"; FAKE_NOW=$((STOPE + 60)) sched boot
check "a boot after stop-at with the metadata server unreachable: the copy stands, powers off" off
check "  and it says it kept the copy" has "did not answer for edgewise-stop-at: keeping $STOP" "$V/journal"
v_scene "$GO" "$STOP"; sched sync; printf 'friday' >"$V/meta/edgewise-go-live-at"; sched sync
check "a metadata value that is not a UTC time: the copy stands, and it says so" bash -c "grep -qx 'GO_LIVE_AT=$GO' '$V/schedule.conf' && grep -q 'is not a UTC time' '$V/journal'"
v_scene - -; printf "GO_LIVE_AT=\$(touch %s/ran)\nSTOP_AT=\`touch %s/ran\`\n" "$V" "$V" >"$V/schedule.conf"; touch "$V/meta-down"; sched boot
check "schedule.conf is read, never run (and a bad value in it is no time)" bash -c "test ! -e '$V/ran' && test ! -e '$V/off' && test ! -e '$V/units/edgewise-go-live.timer'"
v_scene - -; sched sync
check "nothing in the metadata: no timers, nothing enabled" bash -c "test -z \"\$(ls -A '$V/units')\" && test ! -e '$V/enabled/edgewise-go-live.timer'"
v_scene "$GO" -; sched sync; rm -f "$V/meta/edgewise-go-live-at"; sched sync
check "go-live cleared: its timer disabled and removed" bash -c "test ! -e '$V/units/edgewise-go-live.timer' && test ! -e '$V/enabled/edgewise-go-live.timer' && grep -qx 'GO_LIVE_AT=' '$V/schedule.conf'"
v_scene - -; sched bogus || true
check "an unknown command is refused" has "usage: edgewise-schedule" "$V/out"
unset FAKE_NOW
B="$GCP/vm/edgewise-schedule-boot.service"
check "boot unit: at every boot, after the network (the metadata server), before idle stop looks" bash -c "grep -qx 'ExecStart=/usr/local/sbin/edgewise-schedule boot' '$B' && grep -qx 'After=network-online.target' '$B' && grep -qx 'Before=edgewise-idle-stop.timer' '$B' && grep -qx 'WantedBy=multi-user.target' '$B'"
check "go-live and stop-at services run the script's checks, not a bare poweroff" bash -c "grep -qx 'ExecStart=/usr/local/sbin/edgewise-schedule go-live' '$GCP/vm/edgewise-go-live.service' && grep -qx 'ExecStart=/usr/local/sbin/edgewise-schedule stop-at' '$GCP/vm/edgewise-stop-at.service'"
check "provision installs the schedule and enables the boot unit" bash -c "grep -qF 'install -m 0755 \"\$HERE/edgewise-schedule\" /usr/local/sbin/edgewise-schedule' '$GCP/vm/provision.sh' && grep -qF 'install -m 0644 \"\$HERE/edgewise-clock.sh\" /usr/local/lib/edgewise/clock.sh' '$GCP/vm/provision.sh' && grep -qF 'systemctl enable edgewise-schedule-boot.service' '$GCP/vm/provision.sh'"
check "a re-provision never wipes a schedule: it writes no schedule.conf and no timer, it syncs" bash -c "! grep -E '>[[:space:]]*/etc/edgewise/schedule.conf|edgewise-(go-live|stop-at)\\.timer' '$GCP/vm/provision.sh' && grep -qF '/usr/local/sbin/edgewise-schedule sync' '$GCP/vm/provision.sh'"
check "  and it syncs before it decides idle stop (a past go-live wins)" bash -c "[[ \$(grep -n 'edgewise-schedule sync' '$GCP/vm/provision.sh' | cut -d: -f1) -lt \$(grep -n '^idle_min=' '$GCP/vm/provision.sh' | cut -d: -f1) ]]"
check "nothing in the schedule ever deletes the VM, a disk or an IP" bash -c "! grep -nE 'instances delete|disks delete|addresses delete' '$GCP/vm/edgewise-schedule' '$GCP/vm/edgewise-idle-stop'"

echo "== ops.sh schedule (fake gcloud; a stand-in date, now = 2026-12-10T00:00:00Z)"
export FAKE_NOW; FAKE_NOW="$(clock_parse 2026-12-10T00:00:00Z)"
OPS=(env PATH="$WORK/datebin:$PATH" "$GCP/ops.sh")
s_scene() {  # the project and the VM exist, nothing scheduled
  rm -rf "$FAKE_STATE"; mkdir -p "$FAKE_STATE"
  touch "$FAKE_STATE/res-compute_instances:edgewise" "$FAKE_STATE/res-projects:edgewise-demo"
}
s_scene
"${OPS[@]}" schedule set --go-live 2026-12-12T02:00:00Z --stop-at 2026-12-17T08:00:00Z --dry-run >"$WORK/sd.out" 2>&1 || cat "$WORK/sd.out"
check "set --dry-run runs through" has "The VM's side" "$WORK/sd.out"
check "  and calls gcloud never" test ! -e "$FAKE_STATE/calls.log"
check "  plan: go-live in UTC, Pacific and Central" hasf "2026-12-12T02:00:00Z   Fri Dec 11 18:00 PST   Fri Dec 11 20:00 CST" "$WORK/sd.out"
check "  plan: stop-at in UTC, Pacific and Central" hasf "2026-12-17T08:00:00Z   Thu Dec 17 00:00 PST   Thu Dec 17 02:00 CST" "$WORK/sd.out"
check "  plan: 5.25 days x \$1.83 = \$9.61, within the \$13 cap" hasf "on 24/7    5.25 days x \$1.83 a day = \$9.61   (cap \$13: within it)" "$WORK/sd.out"
check "  plan: where the cap would be reached" hasf "cap at    2026-12-19T04:29:30Z" "$WORK/sd.out"
check "  plan: a stopped VM still bills disk and IP" hasf "still bills its disk and IP, about \$0.22 a day" "$WORK/sd.out"
check "  plan: the metadata" hasf "add-metadata edgewise --zone us-central1-f --project edgewise-demo --metadata=edgewise-go-live-at=2026-12-12T02:00:00Z\\,edgewise-stop-at=2026-12-17T08:00:00Z" "$WORK/sd.out"
check "  plan: a custom role with exactly start and stop" hasf "iam roles create edgewiseScheduleStartStop --project edgewise-demo --stage=GA" "$WORK/sd.out"
check "  (the permissions)" hasf "--permissions=compute.instances.start\\,compute.instances.stop" "$WORK/sd.out"
check "  plan: granted to the Compute Engine Service Agent" has "add-iam-policy-binding edgewise-demo --member=serviceAccount:service-PROJECT_NUMBER@compute-system.iam.gserviceaccount.com --role=projects/edgewise-demo/roles/edgewiseScheduleStartStop --condition=None" "$WORK/sd.out"
check "  plan: Google starts it 15 minutes early, once, in UTC" hasf "resource-policies create instance-schedule edgewise-go-live-20261212-0200 --region us-central1 --project edgewise-demo" "$WORK/sd.out"
check "  (cron 01:45 on Dec 12, UTC, ending an hour after go-live)" hasf '--vm-start-schedule=45\ 1\ 12\ 12\ \* --timezone=UTC --end-date=2026-12-12T03:00:00Z' "$WORK/sd.out"
check "  plan: attached to the VM" hasf "add-resource-policies edgewise --resource-policies=edgewise-go-live-20261212-0200 --zone us-central1-f" "$WORK/sd.out"
check "  plan: the VM takes it" has "\\[dry-run\\] on edgewise: .*sudo /usr/local/sbin/edgewise-schedule sync" "$WORK/sd.out"
check "  never the broad role" lacks "compute.instanceAdmin" "$WORK/sd.out"

s_scene
"${OPS[@]}" schedule set --go-live 2026-12-12T02:00:00Z --stop-at 2026-12-17T08:00:00Z >"$WORK/s1.out" 2>&1 || cat "$WORK/s1.out"
check "set: the metadata holds both times" bash -c "grep -qx 'edgewise-go-live-at,2026-12-12T02:00:00Z' '$FAKE_STATE/metadata' && grep -qx 'edgewise-stop-at,2026-12-17T08:00:00Z' '$FAKE_STATE/metadata'"
check "  the role exists" test -f "$FAKE_STATE/res-iam_roles:edgewiseScheduleStartStop"
check "  bound to the project's Compute Engine Service Agent, that role only" bash -c "[[ \$(cat '$FAKE_STATE/bindings') == 'projects/edgewise-demo/roles/edgewiseScheduleStartStop serviceAccount:service-123456789012@compute-system.iam.gserviceaccount.com' ]]"
check "  the instance schedule exists and is the one attached" bash -c "test -f '$FAKE_STATE/res-compute_resource-policies:edgewise-go-live-20261212-0200' && [[ \$(cat '$FAKE_STATE/attached') == edgewise-go-live-20261212-0200 ]]"
check "  the IAM API is enabled for the role (a no-op when it is)" has "services enable iam.googleapis.com" "$FAKE_STATE/calls.log"
check "  the VM synced, through IAP" has "compute ssh edgewise .*--tunnel-through-iap.*edgewise-schedule sync" "$FAKE_STATE/calls.log"
check "  every call targeted edgewise-demo" lacks "^project=(UNSET|[^e])" "$FAKE_STATE/calls.log"
: >"$FAKE_STATE/calls.log"
"${OPS[@]}" schedule set --go-live 2026-12-12T02:00:00Z >"$WORK/s2.out" 2>&1 || cat "$WORK/s2.out"
check "set the same go-live again: creates nothing, attaches nothing" bash -c "! grep -qE 'roles create|resource-policies create|add-resource-policies' '$FAKE_STATE/calls.log'"
"${OPS[@]}" schedule set --go-live 2026-12-12T03:30Z >"$WORK/s3.out" 2>&1 || cat "$WORK/s3.out"
check "a new go-live: the old schedule detached and deleted, the new one the only one attached" bash -c "[[ \$(cat '$FAKE_STATE/attached') == edgewise-go-live-20261212-0330 ]] && test ! -f '$FAKE_STATE/res-compute_resource-policies:edgewise-go-live-20261212-0200' && grep -q 'remove-resource-policies edgewise --resource-policies=edgewise-go-live-20261212-0200' '$FAKE_STATE/calls.log'"
check "  the stop-at already set is kept" grep -qx 'edgewise-stop-at,2026-12-17T08:00:00Z' "$FAKE_STATE/metadata"
check "  the plan says which is new and which is kept" bash -c "grep -q '2026-12-12T03:30:00Z.*(new)' '$WORK/s3.out' && grep -q '2026-12-17T08:00:00Z.*(kept)' '$WORK/s3.out'"
: >"$FAKE_STATE/calls.log"
"${OPS[@]}" schedule set --stop-at 2026-12-16T08:00:00Z >"$WORK/s4.out" 2>&1 || cat "$WORK/s4.out"
check "set --stop-at alone: only the stop-at changes, Google's start is not touched" bash -c "grep -qx 'edgewise-stop-at,2026-12-16T08:00:00Z' '$FAKE_STATE/metadata' && grep -qx 'edgewise-go-live-at,2026-12-12T03:30:00Z' '$FAKE_STATE/metadata' && ! grep -q 'resource-polic' '$FAKE_STATE/calls.log'"
ops_refused() {  # ops_refused <args...>: ops.sh stops before writing anything
  : >"$FAKE_STATE/calls.log"
  if "${OPS[@]}" schedule "$@" >"$WORK/ref.out" 2>&1; then return 1; fi
  ! grep -qE 'add-metadata|remove-metadata|resource-policies|roles create|add-iam' "$FAKE_STATE/calls.log"
}
check "refused: a go-live in the past" ops_refused set --go-live 2026-12-09T23:59:00Z
check "  and it says so" has "not in the future" "$WORK/ref.out"
check "refused: a stop-at in the past" ops_refused set --stop-at 2026-12-01T00:00:00Z
check "refused: now itself" ops_refused set --stop-at 2026-12-10T00:00:00Z
check "refused: a stop-at before go-live (both given)" ops_refused set --go-live 2026-12-12T02:00:00Z --stop-at 2026-12-12T01:00:00Z
check "refused: a stop-at equal to go-live" ops_refused set --go-live 2026-12-12T02:00:00Z --stop-at 2026-12-12T02:00:00Z
check "refused: a stop-at before the go-live already set" ops_refused set --stop-at 2026-12-12T03:00:00Z
check "  and it names the one already set" has "the go-live already set" "$WORK/ref.out"
check "refused: a go-live after the stop-at already set" ops_refused set --go-live 2026-12-18T00:00:00Z
check "refused: a go-live less than 20 minutes away (Google starts 15 minutes early)" ops_refused set --go-live 2026-12-10T00:19:00Z
for bad in "2026-12-12 02:00:00" "2026-12-12T02:00:00-08:00" "2026-12-12T02:00:00+01:00" "2026-02-30T00:00:00Z" "2026-12-12T25:00Z" "tomorrow" "1797040800" ""; do
  check "refused: --go-live '$bad'" ops_refused set --go-live "$bad"
done
check "refused: an unknown flag" ops_refused set --when 2026-12-12T02:00:00Z
check "refused: no time at all" ops_refused set
check "refused: clear with an unknown flag" ops_refused clear --both
bad_setting() { if GO_LIVE_AT=friday "$GCP/ops.sh" schedule status --dry-run >"$WORK/rs.out" 2>&1; then return 1; fi; grep -q "GO_LIVE_AT is a UTC time" "$WORK/rs.out"; }
check "refused: a GO_LIVE_AT setting that is not a UTC time" bad_setting
check "accepted: the minute form, and +00:00" bash -c "PATH='$WORK/datebin:$PATH' '$GCP/ops.sh' schedule set --go-live 2026-12-12T02:00Z --stop-at 2026-12-13T02:00:00+00:00 --dry-run"
s_scene
PATH="$WORK/datebin:$PATH" GO_LIVE_AT=2026-12-12T02:00:00Z STOP_AT=2026-12-15T00:00:00Z "$GCP/ops.sh" schedule set >"$WORK/s5.out" 2>&1 || cat "$WORK/s5.out"
check "set with no flag takes GO_LIVE_AT and STOP_AT from the settings" bash -c "grep -qx 'edgewise-go-live-at,2026-12-12T02:00:00Z' '$FAKE_STATE/metadata' && grep -qx 'edgewise-stop-at,2026-12-15T00:00:00Z' '$FAKE_STATE/metadata'"
s_scene
FAKE_VM_STATUS=TERMINATED "${OPS[@]}" schedule set --go-live 2026-12-12T02:00:00Z --stop-at 2026-12-17T08:00:00Z >"$WORK/s6.out" 2>&1 || cat "$WORK/s6.out"
check "set while the VM is stopped (idle stop): metadata and Google's start, no SSH" bash -c "grep -q edgewise-go-live-at '$FAKE_STATE/metadata' && test -s '$FAKE_STATE/attached' && ! grep -q 'compute ssh' '$FAKE_STATE/calls.log'"
check "  it says the VM takes it at its next boot" has "takes the schedule from its metadata at its next boot" "$WORK/s6.out"
"${OPS[@]}" schedule set --go-live 2026-12-20T02:00:00Z --stop-at 2026-12-28T02:00:00Z >"$WORK/s7.out" 2>&1 || cat "$WORK/s7.out"
check "cost: a stop-at past the cap says OVER IT, by how much" hasf "on 24/7    8.00 days x \$1.83 a day = \$14.64   (cap \$13: OVER IT by \$1.64)" "$WORK/s7.out"
"${OPS[@]}" schedule status >"$WORK/st.out" 2>&1 || cat "$WORK/st.out"
check "status: both times, in UTC, Pacific and Central" bash -c "grep -qF '2026-12-20T02:00:00Z   Sat Dec 19 18:00 PST   Sat Dec 19 20:00 CST' '$WORK/st.out' && grep -qF '2026-12-28T02:00:00Z' '$WORK/st.out'"
check "  Google's start, attached" hasf "edgewise-go-live-20261220-0200: fake-schedule | UTC | fake-expiry | READY" "$WORK/st.out"
check "  the service agent's binding" hasf "service-123456789012@compute-system.iam.gserviceaccount.com may start the VM" "$WORK/st.out"
check "  the VM's own copy and idle stop" has "edgewise-schedule status" "$FAKE_STATE/calls.log"
check "  the cost line" hasf "8.00 days x \$1.83 a day = \$14.64" "$WORK/st.out"
FAKE_VM_STATUS=TERMINATED "${OPS[@]}" schedule status >"$WORK/st2.out" 2>&1 || cat "$WORK/st2.out"
check "status with the VM stopped: says so, no SSH attempt needed" has "edgewise is TERMINATED: stopped by idle stop, the stop-at, or by hand" "$WORK/st2.out"
: >"$FAKE_STATE/calls.log"
"${OPS[@]}" schedule clear --stop-at >"$WORK/c1.out" 2>&1 || cat "$WORK/c1.out"
check "clear --stop-at: only the stop-at goes; go-live and Google's start stay" bash -c "! grep -q edgewise-stop-at '$FAKE_STATE/metadata' && grep -q edgewise-go-live-at '$FAKE_STATE/metadata' && test -s '$FAKE_STATE/attached'"
check "  the VM synced" has "edgewise-schedule sync" "$FAKE_STATE/calls.log"
FAKE_VM_STATUS=TERMINATED "${OPS[@]}" schedule clear --go-live >"$WORK/c2.out" 2>&1 || cat "$WORK/c2.out"
check "clear --go-live (VM stopped): metadata gone, Google's start detached and deleted" bash -c "! grep -q edgewise-go-live-at '$FAKE_STATE/metadata' && test ! -s '$FAKE_STATE/attached' && test ! -f '$FAKE_STATE/res-compute_resource-policies:edgewise-go-live-20261220-0200'"
"${OPS[@]}" schedule set --go-live 2026-12-12T02:00:00Z --stop-at 2026-12-17T08:00:00Z >/dev/null 2>&1 || true
"${OPS[@]}" schedule clear >"$WORK/c3.out" 2>&1 || cat "$WORK/c3.out"
check "clear: both go, and Google's start" bash -c "! grep -qE 'edgewise-(go-live|stop)' '$FAKE_STATE/metadata' && test ! -s '$FAKE_STATE/attached'"
check "the schedule never deletes the VM, a disk or an IP" lacks "instances delete|disks delete|addresses delete|projects delete" "$FAKE_STATE/calls.log"
s_scene
for args in "set --go-live 2026-12-12T02:00:00Z" "set --stop-at 2026-12-17T08:00:00Z" "status" "clear" "clear --go-live" "clear --stop-at"; do
  # shellcheck disable=SC2086 # the arguments are split on purpose
  check "ops schedule $args --dry-run" "${OPS[@]}" schedule $args --dry-run
done
check "those dry runs changed nothing and called gcloud never" bash -c "test ! -e '$FAKE_STATE/calls.log' && test ! -e '$FAKE_STATE/metadata' && test ! -e '$FAKE_STATE/attached'"
check "idle-stop on 10 still works: writes the minutes, starts the timer" bash -c "'$GCP/ops.sh' idle-stop on 10 >/dev/null 2>&1; grep -q 'IDLE_MIN=10.*enable --now edgewise-idle-stop.timer' '$FAKE_STATE/calls.log'"
check "idle-stop refuses 4 minutes" bash -c "! '$GCP/ops.sh' idle-stop on 4 --dry-run"
unset FAKE_NOW

echo "== install-relate.sh: a signed SHA256SUMS, the binary's sha256, the version (stand-ins for curl and uname)"
R="$WORK/relate"; mkdir -p "$R/bin" "$R/dl/v1.6.0" "$R/kit"
cp "$GCP/vm/install-relate.sh" "$R/kit/"
ssh-keygen -q -t ed25519 -N '' -C release -f "$R/key" >/dev/null
ssh-keygen -q -t ed25519 -N '' -C someone-else -f "$R/other" >/dev/null
printf 'relate-release %s\n' "$(cut -d' ' -f1,2 "$R/key.pub")" >"$R/kit/relate-allowed-signers"
check "the real allowed-signers file is one ed25519 key for relate-release" bash -c "[[ \$(wc -l <'$GCP/vm/relate-allowed-signers') -eq 1 ]] && grep -qE '^relate-release ssh-ed25519 AAAAC3NzaC1lZDI1NTE5[A-Za-z0-9+/]{48} relate-release$' '$GCP/vm/relate-allowed-signers'"
cat >"$R/bin/curl" <<EOF
#!/usr/bin/env bash
out="" url=""
while [[ \$# -gt 0 ]]; do case "\$1" in -o) out="\$2"; shift 2 ;; https://*) url="\$1"; shift ;; *) shift ;; esac; done
echo "\$url" >>"$R/curl.log"
src="$R/dl/\${url#https://github.com/relatedb/relate/releases/download/}"
[[ -f "\$src" ]] || exit 22
cp "\$src" "\$out"
EOF
cat >"$R/bin/uname" <<'EOF'
#!/bin/sh
case "$1" in -m) echo x86_64 ;; *) echo Linux ;; esac
EOF
chmod +x "$R/bin/curl" "$R/bin/uname"
release() {  # release <version the binary says> <signing key>: the files a release would have
  local d="$R/dl/v1.6.0"
  printf '#!/bin/sh\necho "Relate %s"\n' "$1" >"$d/relate-linux-amd64"
  (cd "$d" && shasum -a 256 relate-linux-amd64 >SHA256SUMS)
  rm -f "$d/SHA256SUMS.sig"
  ssh-keygen -q -Y sign -f "$2" -n relate-release "$d/SHA256SUMS" >/dev/null 2>&1
}
install_relate() { PATH="$R/bin:$PATH" RELATE_PREFIX="$R/$1" bash "$R/kit/install-relate.sh" >"$R/out" 2>&1; }
release v1.6.0 "$R/key"
check "a good release installs" install_relate opt
check "the installed binary is the pinned version" bash -c "[[ \"\$('$R/opt/bin/relate' --version)\" == 'Relate v1.6.0' ]]"
check "it says both checks passed" hasf "signature and sha256 checked" "$R/out"
n="$(lines "$R/curl.log")"
check "a second run finds it in place" install_relate opt
check "and downloads nothing" test "$(lines "$R/curl.log")" -eq "$n"
release v1.6.0 "$R/key"; printf 'tampered\n' >>"$R/dl/v1.6.0/relate-linux-amd64"
check "a binary changed after signing is refused" bash -c "! PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t1' bash '$R/kit/install-relate.sh'"
check "and nothing is installed" test ! -e "$R/t1/bin/relate"
(cd "$R/dl/v1.6.0" && shasum -a 256 relate-linux-amd64 >SHA256SUMS)
check "a SHA256SUMS rewritten to match it fails the signature" bash -c "PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t2' bash '$R/kit/install-relate.sh' 2>&1 | grep -q 'not Relate.s release key'"
check "and nothing is installed" test ! -e "$R/t2/bin/relate"
release v1.6.0 "$R/other"
check "a release signed by another key is refused" bash -c "PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t3' bash '$R/kit/install-relate.sh' 2>&1 | grep -q 'not Relate.s release key'"
check "  and nothing is installed" test ! -e "$R/t3/bin/relate"
release v1.4.9 "$R/key"
check "a signed binary that names another version is refused" bash -c "PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t4' bash '$R/kit/install-relate.sh' 2>&1 | grep -q \"says 'Relate v1.4.9'\""
check "and nothing is installed" test ! -e "$R/t4/bin/relate"
rm -f "$R/dl/v1.6.0/SHA256SUMS.sig"
check "a release with no signature is refused" bash -c "! PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t5' bash '$R/kit/install-relate.sh'"
check "a version that is not vX.Y.Z is refused" bash -c "! PATH='$R/bin:$PATH' RELATE_VERSION=latest RELATE_PREFIX='$R/t6' bash '$R/kit/install-relate.sh'"

echo "== install-claude-code.sh: pinned, checked, switched by one rename (stand-ins for node, npm and the installer)"
C="$WORK/cc"; mkdir -p "$C/bin"
printf '#!/bin/sh\necho v20.19.2\n' >"$C/bin/node"
# npm's own layout: the package under lib/node_modules, bin/claude a relative link to its entry point.
cat >"$C/bin/npm" <<EOF
#!/usr/bin/env bash
echo "\$*" >>"$C/npm.log"
prefix="" spec=""
while [[ \$# -gt 0 ]]; do case "\$1" in --prefix) prefix="\$2"; shift 2 ;; @anthropic-ai/claude-code@*) spec="\$1"; shift ;; *) shift ;; esac; done
v="\${spec##*@}"
if [[ -f "$C/says" ]]; then v="\$(cat "$C/says")"; fi
pkg="\$prefix/lib/node_modules/@anthropic-ai/claude-code"
mkdir -p "\$pkg" "\$prefix/bin"
printf '#!/bin/sh\\necho "%s (Claude Code)"\\n' "\$v" >"\$pkg/cli.js"
chmod +x "\$pkg/cli.js"
ln -s ../lib/node_modules/@anthropic-ai/claude-code/cli.js "\$prefix/bin/claude"
EOF
# Anthropic's installer, as it lays things out: the binary under ~/.local/share, ~/.local/bin/claude a link to it.
cat >"$C/install.sh" <<'EOF'
#!/bin/bash
set -e
v="$1"
mkdir -p "$HOME/.local/share/claude/versions" "$HOME/.local/bin"
printf '#!/bin/sh\necho "%s (Claude Code)"\n' "$v" >"$HOME/.local/share/claude/versions/$v"
chmod +x "$HOME/.local/share/claude/versions/$v"
ln -sf "$HOME/.local/share/claude/versions/$v" "$HOME/.local/bin/claude"
EOF
cat >"$C/bin/curl" <<EOF
#!/usr/bin/env bash
out=""
while [[ \$# -gt 0 ]]; do case "\$1" in -o) out="\$2"; shift 2 ;; *) shift ;; esac; done
cp "$C/install.sh" "\$out"
EOF
chmod +x "$C/bin/node" "$C/bin/npm" "$C/bin/curl"
cc() {  # cc <root> <version> [method]
  PATH="$C/bin:$PATH" CLAUDE_ROOT="$C/$1" CLAUDE_CODE_VERSION="$2" CLAUDE_CODE_METHOD="${3:-npm}" \
    bash "$GCP/vm/install-claude-code.sh" >"$C/out" 2>&1
}
says() { [[ "$("$C/$1/claude-code/bin/claude" --version)" == "$2 (Claude Code)" ]]; }
points() { [[ "$(readlink "$C/$1/claude-code")" == "$C/$1/claude-code-$2" ]]; }
check "npm: installs 2.1.340" cc root 2.1.340
check "the link names it, and it answers as 2.1.340" bash -c "$(declare -f says points); C='$C'; points root 2.1.340 && says root 2.1.340"
check "npm was asked for exactly that version" hasf "install --global --prefix" "$C/npm.log"
check "  @anthropic-ai/claude-code@2.1.340" hasf "@anthropic-ai/claude-code@2.1.340" "$C/npm.log"
check "nobody but its owner may change it" bash -c "! find '$C/root/claude-code-2.1.340' ! -type l \( -perm -g+w -o -perm -o+w \) | grep -q ."
n="$(lines "$C/npm.log")"
check "a second run finds it live" cc root 2.1.340
check "and installs nothing" test "$(lines "$C/npm.log")" -eq "$n"
check "a new version switches the link" cc root 2.1.341
check "  to 2.1.341" bash -c "$(declare -f says points); C='$C'; points root 2.1.341 && says root 2.1.341"
check "  keeping 2.1.340 for going back" test -x "$C/root/claude-code-2.1.340/bin/claude"
cc root 2.1.342 || true
check "one more keeps only the one before" bash -c "test -d '$C/root/claude-code-2.1.341' && test ! -e '$C/root/claude-code-2.1.340'"
echo 2.1.339 >"$C/says"
check "a package that names another version is refused" bash -c "! PATH='$C/bin:$PATH' CLAUDE_ROOT='$C/root' CLAUDE_CODE_VERSION=2.1.343 bash '$GCP/vm/install-claude-code.sh'"
rm -f "$C/says"
check "  and the live one is untouched" bash -c "$(declare -f says points); C='$C'; points root 2.1.342 && says root 2.1.342"
check "  with nothing of 2.1.343 left behind" bash -c "test ! -e '$C/root/claude-code-2.1.343' && ! ls -A '$C/root' | grep -q '^\\.claude-code-install'"
check "a version that is not X.Y.Z is refused" bash -c "! PATH='$C/bin:$PATH' CLAUDE_ROOT='$C/v' CLAUDE_CODE_VERSION=latest bash '$GCP/vm/install-claude-code.sh'"
mkdir -p "$C/real/claude-code"
check "a real folder where the link goes is left alone" bash -c "! PATH='$C/bin:$PATH' CLAUDE_ROOT='$C/real' bash '$GCP/vm/install-claude-code.sh'"
check "native: Anthropic's installer, exactly that version" cc nat 2.1.340 native
check "  the one binary copied out, answering as 2.1.340" bash -c "$(declare -f says points); C='$C'; points nat 2.1.340 && says nat 2.1.340 && test -f '$C/nat/claude-code-2.1.340/bin/claude' && test ! -L '$C/nat/claude-code-2.1.340/bin/claude'"
cat >"$C/install.sh" <<'EOF'
#!/bin/bash
mkdir -p "$HOME/.local/bin"; ln -sf /bin/echo "$HOME/.local/bin/claude"
EOF
check "native: a claude that points outside the installer's scratch home is refused" bash -c "! PATH='$C/bin:$PATH' CLAUDE_ROOT='$C/nat2' CLAUDE_CODE_METHOD=native bash '$GCP/vm/install-claude-code.sh'"

echo "== edgewise-runner-ctl (stand-ins for the runner's python and systemctl)"
X="$WORK/ctl"; mkdir -p "$X/etc" "$X/run" "$X/state" "$X/app/venv/bin" "$X/app/app" "$X/bin"
ln -s "$REPO/src" "$X/app/app/src"
printf '# written by provision.sh\nEDGEWISE_RUNNER_HOST=127.0.0.1\nEDGEWISE_RUNNER_PORT=8840\nEDGEWISE_RUNNER_STATE_DIR=/var/lib/edgewise-runner\n' >"$X/etc/runner.env"
REAL_PY="${EDGEWISE_PYTHON:-}"
cat >"$X/app/venv/bin/python" <<EOF
#!/usr/bin/env bash
# "-c": the real interpreter, so a setting is checked by the runner's own RunnerConfig. Anything else is
# recorded: the arguments, and the token as the environment carried it.
if [[ "\$1" == -c ]]; then exec "${REAL_PY:-false}" "\$@"; fi
{ printf 'argv:'; printf ' [%s]' "\$@"; printf '\\n'; printf 'token:%s\\n' "\${CLAUDE_CODE_OAUTH_TOKEN:-none}"; printf 'home:%s\\n' "\$HOME"; } >>"$X/py.log"
EOF
cat >"$X/bin/systemctl" <<EOF
#!/usr/bin/env bash
echo "\$*" >>"$X/systemctl.log"
if [[ "\$1" == is-active ]]; then test -e "$X/active"; fi
EOF
chmod +x "$X/app/venv/bin/python" "$X/bin/systemctl"
: >"$X/py.log"; : >"$X/systemctl.log"
ctl() {
  RUNNER_ETC="$X/etc" RUNNER_RUN="$X/run" RUNNER_STATE="$X/state" EDGEWISE_CURRENT="$X/app" SYSTEMCTL="$X/bin/systemctl" \
    AS_RUNNER='' RUNNER_HEALTH_URL="file://$X/health.json" bash "$GCP/vm/edgewise-runner-ctl" "$@" >"$X/out" 2>&1
}
token="test-token-$RANDOM$RANDOM-not-real"
check "check runs the runner's own check" ctl check
check "  as its module, in its own home folder" bash -c "grep -qF 'argv: [-m] [edgewise.runner] [check]' '$X/py.log' && grep -qF 'home:$X/state' '$X/py.log'"
ctl once "Who owns launch?" || true
check "once with no token on the machine is refused" hasf "no sign-in token on this machine" "$X/out"
check "  and runs nothing" lacks "once" "$X/py.log"
printf 'CLAUDE_CODE_OAUTH_TOKEN=%s\n' "$token" >"$X/run/secrets.env"; chmod 600 "$X/run/secrets.env"
: >"$X/py.log"
check "once runs one question" ctl once "Who owns launch?"
check "  the question as one argument" hasf "argv: [-m] [edgewise.runner] [once] [Who owns launch?]" "$X/py.log"
check "  the token by the environment" hasf "token:$token" "$X/py.log"
check "  and never on a command line" bash -c "! grep '^argv:' '$X/py.log' | grep -qF '$token'"
touch "$X/active"; printf '{"ok":true,"live":false}' >"$X/health.json"; : >"$X/py.log"
ctl once "Who owns launch?" || true
check "while the service is not live yet, once refuses and says so" hasf "the runner is not live yet" "$X/out"
check "  and runs nothing" test "$(lines "$X/py.log")" -eq 0
printf '{"ok":true,"live":true}' >"$X/health.json"
check "once the service is live, once runs" ctl once "Who owns launch?"
rm -f "$X/active"
check "show prints both files" bash -c "RUNNER_ETC='$X/etc' AS_RUNNER= bash '$GCP/vm/edgewise-runner-ctl' show | grep -q '^EDGEWISE_RUNNER_PORT=8840$'"
for bad in "EDGEWISE_RUNNER_PORT=9000" "EDGEWISE_RUNNER_HOST=0.0.0.0" "EDGEWISE_RUNNER_STATE_DIR=/tmp" "PATH=/tmp" "EDGEWISE_RUNNER_MODEL=a b" "EDGEWISE_RUNNER_MODEL=\$(id)"; do
  if ctl set "$bad"; then r=0; else r=1; fi
  check "set refuses $bad" test "$r" -eq 1
done
check "  and changed nothing, restarted nothing" bash -c "test ! -e '$X/etc/runner.local.env' && ! grep -q restart '$X/systemctl.log'"
if [[ -n "$REAL_PY" ]]; then
  check "set checks the value with the runner's own settings code, then restarts it" ctl set EDGEWISE_RUNNER_DAILY_RUNS=40
  check "  the change is in runner.local.env" has "^EDGEWISE_RUNNER_DAILY_RUNS=40$" "$X/etc/runner.local.env"
  check "  and the runner restarted" hasf "restart edgewise-runner.service" "$X/systemctl.log"
  ctl set EDGEWISE_RUNNER_DAILY_RUNS=60 || true; ctl set EDGEWISE_RUNNER_PROMPT_MODE=append || true
  check "set again replaces the line, and a second setting sits beside it" bash -c "[[ \$(grep -c DAILY_RUNS '$X/etc/runner.local.env') == 1 ]] && grep -q '^EDGEWISE_RUNNER_DAILY_RUNS=60$' '$X/etc/runner.local.env' && grep -q '^EDGEWISE_RUNNER_PROMPT_MODE=append$' '$X/etc/runner.local.env'"
  cp "$X/etc/runner.local.env" "$X/before"; n="$(grep -c restart "$X/systemctl.log")"
  for bad in "EDGEWISE_RUNNER_DAILY_RUNS=lots" "EDGEWISE_RUNNER_PROMPT_MODE=sideways" "EDGEWISE_RUNNER_EFFORT=extreme" "EDGEWISE_RUNNER_MODEL=claude-opus-5-5" "EDGEWISE_RUNNER_USAGE_STOP=2" "EDGEWISE_RUNNER_ALLOWED_ORIGINS=http://x.example"; do
    ctl set "$bad" || true
    check "set refuses what the runner would refuse: $bad" bash -c "grep -q 'bad setting' '$X/out' && grep -q 'nothing was changed' '$X/out'"
  done
  check "  the file is as it was, and nothing restarted" bash -c "cmp -s '$X/before' '$X/etc/runner.local.env' && [[ \$(grep -c restart '$X/systemctl.log') == $n ]]"
  check "unset goes back to the default" ctl unset EDGEWISE_RUNNER_DAILY_RUNS
  check "  the line is gone, the other stays" bash -c "! grep -q DAILY_RUNS '$X/etc/runner.local.env' && grep -q PROMPT_MODE '$X/etc/runner.local.env'"
  check "no temporary files left in /etc/edgewise" bash -c "! ls -A '$X/etc' | grep -q '^\\.runner'"
else
  echo "  skip  edgewise-runner-ctl set/unset against the runner's settings code (set EDGEWISE_PYTHON)"
fi
check "the token never reached a log here" bash -c "! grep -rqF '$token' '$X/systemctl.log' '$X/out' '$X/etc'"

echo "== the runner's unit, route, health check and release"
U="$GCP/vm/edgewise-runner.service.tmpl"
check "unit: restarts on any exit" has "^Restart=always$" "$U"
check "unit: runs the runner's serve command from the current release" has "^ExecStart=/opt/edgewise/current/venv/bin/python -m edgewise.runner serve$" "$U"
check "unit: its own user, not the public service's" has "^User=edgewise-runner$" "$U"
check "unit: the token fetched as root before start, and optional (\"-+\")" hasf "ExecStartPre=-+/usr/local/sbin/edgewise-fetch-secret @RUNNER_SECRET_NAME@ /run/edgewise-runner/secrets.env CLAUDE_CODE_OAUTH_TOKEN edgewise-runner" "$U"
check "unit: the token file loaded only if it is there" has "^EnvironmentFile=-/run/edgewise-runner/secrets.env$" "$U"
check "unit: no API key, ever" lacks "ANTHROPIC_API_KEY" "$U"
check "unit: stopping it stops every Claude Code process it started" has "^KillMode=control-group$" "$U"
check "unit: one run killed for memory does not end the service" has "^OOMPolicy=continue$" "$U"
check "unit: memory capped" bash -c "grep -q '^MemoryMax=@RUNNER_MEMORY_MAX@$' '$U' && grep -q '^MemoryHigh=@RUNNER_MEMORY_HIGH@$' '$U'"
check "unit: sandboxed" bash -c "grep -q '^NoNewPrivileges=true$' '$U' && grep -q '^ProtectSystem=strict$' '$U' && grep -q '^CapabilityBoundingSet=$' '$U'"
check "the fetch helper takes the four arguments the unit gives it" hasf "<secret name> <output file> <ENV_NAME> <owner user>" "$GCP/vm/edgewise-fetch-secret"
for tmpl in edgewise-runner.service.tmpl runner.caddy edgewise-healthcheck edgewise-live.service.tmpl live.caddy; do
  missing=""
  while IFS= read -r marker; do
    grep -qF "s|$marker|" "$GCP/vm/provision.sh" || missing+=" $marker"
  done < <(grep -v '^#' "$GCP/vm/$tmpl" | grep -oE '@[A-Z_]+@' | sort -u)
  check "every @MARKER@ in $tmpl is filled by provision.sh${missing:+ (missing:$missing)}" test -z "$missing"
done
check "runner.env names only settings the runner reads" bash -c "
  for k in \$(sed -n '/^cat >\/etc\/edgewise\/runner.env/,/^EOF/p' '$GCP/vm/provision.sh' | grep -oE '^EDGEWISE_RUNNER_[A-Z_]+' | sed 's/^EDGEWISE_RUNNER_//'); do
    grep -qE \"\\(\\\"\$k\\\"\" '$REPO/src/edgewise/runner/config.py' || { echo \$k; exit 1; }
  done"
check "runner.env: loopback, one trusted proxy (Caddy), no token" bash -c "grep -q '^EDGEWISE_RUNNER_HOST=127.0.0.1$' '$GCP/vm/provision.sh' && grep -q '^EDGEWISE_RUNNER_TRUSTED_PROXIES=1$' '$GCP/vm/provision.sh' && ! grep -q 'OAUTH' '$GCP/vm/provision.sh'"
check "runner.env points at what the installers install" bash -c "grep -q '^EDGEWISE_RUNNER_CLAUDE=/opt/claude-code/bin/claude$' '$GCP/vm/provision.sh' && grep -q 'CLAUDE_ROOT:=/opt}' '$GCP/vm/install-claude-code.sh' && grep -q '^EDGEWISE_RUNNER_RELATE=/opt/relate/bin/relate$' '$GCP/vm/provision.sh' && grep -q 'RELATE_PREFIX:=/opt/relate}' '$GCP/vm/install-relate.sh'"
RC="$GCP/vm/runner.caddy"
check "route: /api/compare/* goes to the runner's loopback port" bash -c "grep -qF 'handle /api/compare/* {' '$RC' && grep -qF 'reverse_proxy 127.0.0.1:@RUNNER_PORT@ {' '$RC'"
check "route: each SSE frame passes as it comes" hasf "flush_interval -1" "$RC"
rht="$(sed -n 's/.*response_header_timeout \([0-9]*\)s.*/\1/p' "$RC")"
tos="$(sed -n 's/.*timeout_seconds: float = \([0-9]*\).*/\1/p' "$REPO/src/edgewise/runner/config.py")"
check "route: Caddy waits for a plain /run (${rht:-?} s) longer than the runner's own timeout (${tos:-?} s)" test "${rht:-0}" -gt "${tos:-999}"
check "the stream tells proxies not to compress or hold it (Caddy's encode)" hasf '"Cache-Control": "no-store, no-transform"' "$REPO/src/edgewise/runner/app.py"
check "the Caddyfile imports the routes before its catch-all" bash -c "[[ \$(grep -n 'import /etc/caddy/routes.d' '$GCP/vm/Caddyfile.tmpl' | cut -d: -f1) -lt \$(grep -n '^	handle {' '$GCP/vm/Caddyfile.tmpl' | cut -d: -f1) ]]"
check "provision drops the route and stops the runner when RUNNER=off" bash -c "grep -qF 'rm -f /etc/caddy/routes.d/20-runner.caddy' '$GCP/vm/provision.sh' && grep -qF 'systemctl disable --now edgewise-runner.service' '$GCP/vm/provision.sh'"
check "health: the runner gets its own three-miss count when enabled" hasf "check_unit edgewise-runner.service \"http://127.0.0.1:\${RUNNER_PORT}/api/compare/health\"" "$GCP/vm/edgewise-healthcheck"
check "release: the runner restarts with the service" hasf "if runner_enabled; then \"\$SYSTEMCTL\" restart edgewise-runner.service" "$GCP/vm/release.sh"
check "release: and must answer its health check" hasf "\"\$RUNNER_BASE/api/compare/health\"" "$GCP/vm/release.sh"

echo "== the live service's unit and route"
L="$GCP/vm/edgewise-live.service.tmpl"
check "unit: restarts on any exit" has "^Restart=always$" "$L"
check "unit: runs the live command from the current release, on the demo store, with its own state folder" bash -c "
  tr -d '\\\\\\n' <'$L' | tr -s ' ' | grep -qF 'ExecStart=/opt/edgewise/current/venv/bin/python -m edgewise.runner live --store /var/lib/edgewise/stores/demo.rl --state /var/lib/edgewise-live --host 127.0.0.1 --port @LIVE_PORT@ --public-host @DOMAIN@ --trusted-proxies 1 --brief-per-minute 20 --mcp-per-minute 60@LIVE_ORIGIN_ARGS@'"
check "unit: the public service's user and group (it reads the store and the model cache)" bash -c "grep -qx 'User=edgewise' '$L' && grep -qx 'Group=edgewise' '$L'"
check "unit: its state folder made by systemd, mode 0700" bash -c "grep -qx 'StateDirectory=edgewise-live' '$L' && grep -qx 'StateDirectoryMode=0700' '$L'"
check "unit: offline (the model from the cache, never the network)" bash -c "grep -qx 'Environment=HF_HUB_OFFLINE=1' '$L' && grep -qx 'Environment=EDGEWISE_MODEL_CACHE=/var/lib/edgewise/models' '$L'"
check "unit: no secret and no token file" bash -c "! grep -qE 'EnvironmentFile|ExecStartPre|SECRET|TOKEN|KEY=' '$L'"
check "unit: memory capped, tasks capped" bash -c "grep -qx 'MemoryMax=@LIVE_MEMORY_MAX@' '$L' && grep -qx 'MemoryHigh=@LIVE_MEMORY_HIGH@' '$L' && grep -qx 'TasksMax=256' '$L'"
missing=""
for line in $(sed -n '/^NoNewPrivileges=/,/^UMask=/p' "$GCP/vm/edgewise.service.tmpl" | grep -v '^#' | tr ' ' '~'); do
  grep -qxF "${line//\~/ }" "$L" || missing+=" ${line//\~/ }"
done
check "unit: every sandbox line of the public service's unit${missing:+ (missing:$missing)}" test -z "$missing"
LC="$GCP/vm/live.caddy"
check "route: /api/brief*, /api/fence*, /api/live/* and /mcp/*, and nothing else" bash -c "grep -v '^#' '$LC' | grep -qx '@edgewise_live path /api/brief\\* /api/fence\\* /api/live/\\* /mcp/\\*'"
check "route: to the live service's loopback port" bash -c "grep -qF 'handle @edgewise_live {' '$LC' && grep -qF 'reverse_proxy 127.0.0.1:@LIVE_PORT@ {' '$LC' && [[ \$(grep -c reverse_proxy '$LC') == 1 ]]"
check "route: MCP streams pass as they come, with dial and header timeouts" bash -c "grep -qF 'flush_interval -1' '$LC' && grep -qE 'dial_timeout [0-9]+s' '$LC' && grep -qE 'response_header_timeout [0-9]+s' '$LC'"
check "route: installed as 10-live.caddy, before the runner's 20-runner.caddy" bash -c "grep -qF 'render \"\$HERE/live.caddy\" >/etc/caddy/routes.d/10-live.caddy' '$GCP/vm/provision.sh'"
check "the relay keeps a working /mcp/* under the catch-all (the live service off)" bash -c "grep -A2 '^[[:space:]]handle {' '$GCP/vm/Caddyfile.tmpl' | grep -qF 'reverse_proxy 127.0.0.1:@APP_PORT@'"
check "provision: LIVE_PORT reaches the VM's deploy.env (release.sh reads it)" hasf "LIVE_PORT=\${LIVE_PORT}" "$GCP/vm/provision.sh"
check "provision: the live service's share of memory, written down" bash -c "grep -qF 'live_max=\$((total_mb * 15 / 100))' '$GCP/vm/provision.sh' && grep -qF 'mem_max=\$((total_mb * 35 / 100))' '$GCP/vm/provision.sh' && grep -qF 'runner_max=\$((total_mb * 50 / 100))' '$GCP/vm/provision.sh'"

echo "== the question never lands in a log (Caddy's filters)"
CF="$GCP/vm/Caddyfile.tmpl"
# One regexp rewrites the URI in both logs (Caddyfile.tmpl says what it drops and why). The rule, a table of
# targets and 20,000 random ones, with Python's re (it agrees with Go's on this pattern); a real Caddy below.
if python3 "$HERE/test-log-uri.py" "$CF" >"$WORK/log-uri.out" 2>&1; then lu_rc=0; else lu_rc=$?; fi
cat "$WORK/log-uri.out"
pass=$((pass + $(grep -c '^  ok ' "$WORK/log-uri.out" || true)))
fail=$((fail + $(grep -c '^  FAIL' "$WORK/log-uri.out" || true)))
check "  test-log-uri.py ran to the end" test "$lu_rc" = 0
# Each log's filter, read as the list of its fields (the regexp itself shown as RULE): exactly these, in order.
log_fields() {  # log_fields <the log's output line> <its fields, one per line>
  python3 -c '
import re, sys
text, start, want = open(sys.argv[1]).read(), sys.argv[2], sys.argv[3].split("\n")
block = text[text.index(start):]
block = block[block.index("fields {") + len("fields {"):]
block = block[:block.index("\n\t\t\t}")]
got = [re.sub(r"^request>uri regexp \S+ ", "request>uri regexp RULE ", line.strip()) for line in block.strip().split("\n")]
sys.exit(got != want)' "$CF" "$1" "$2"
}
check "access log: addresses, request headers and response headers dropped, the URI rewritten" log_fields \
  "output file /var/log/caddy/access.log" $'request>remote_ip delete\nrequest>client_ip delete\nrequest>headers delete\nrequest>uri regexp RULE "${1}${2}${3}"\nresp_headers delete'
check "Caddy's own log (the journal): addresses and headers dropped, the URI rewritten" log_fields \
  "output stderr" $'request>remote_ip delete\nrequest>client_ip delete\nrequest>headers delete\nrequest>uri regexp RULE "${1}${2}${3}"'
check "the health check logs only its own URLs, which carry no query" bash -c "! grep -E 'logger .*\\\$body' '$GCP/vm/edgewise-healthcheck' && ! grep -qF '?' <(grep -oE 'http://127.0.0.1:[^\"]*' '$GCP/vm/edgewise-healthcheck')"
check "release.sh never asks the live service a question" lacks "api/brief" "$GCP/vm/release.sh"
if command -v caddy >/dev/null 2>&1; then
  C="$WORK/caddy"; mkdir -p "$C/routes" "$C/data"
  CP=18480 DEAD_APP=18481 DEAD_LIVE=18482 DEAD_RUNNER=18483
  # The template as provision renders it, with the site on plain HTTP on loopback, the files under $C, and
  # every upstream a closed port: each request becomes a 502, which is when Caddy's own log writes it out.
  python3 - "$CF" "$C" "$CP" "$DEAD_APP" >"$C/Caddyfile" <<'PY'
import sys
text, c, port, app = open(sys.argv[1]).read(), sys.argv[2], sys.argv[3], sys.argv[4]
text = text.replace("@ACME_EMAIL_LINE@", f"\tadmin off\n\tauto_https off\n\tstorage file_system {c}/data\n")
text = text.replace("@DOMAIN@ {", f"http://127.0.0.1:{port} {{").replace("@APP_PORT@", app)
text = text.replace("/var/log/caddy/access.log", f"{c}/access.log").replace("/etc/caddy/routes.d/", f"{c}/routes/")
sys.stdout.write(text)
PY
  sed "s|@LIVE_PORT@|$DEAD_LIVE|g" "$GCP/vm/live.caddy" >"$C/routes/10-live.caddy"
  sed "s|@RUNNER_PORT@|$DEAD_RUNNER|g" "$GCP/vm/runner.caddy" >"$C/routes/20-runner.caddy"
  check "caddy validate: the Caddyfile with the live and runner routes ($(caddy version 2>/dev/null | cut -d' ' -f1))" caddy validate --config "$C/Caddyfile" --adapter caddyfile
  HOME="$C" caddy run --config "$C/Caddyfile" --adapter caddyfile >"$C/stderr.log" 2>&1 &
  caddy_pid=$!
  for _ in $(seq 1 50); do curl -s -o /dev/null "http://127.0.0.1:$CP/health" && break; sleep 0.1; done
  for path in '/api/brief?q=SECRETQ1&lang=en' '/api/brief?%71=SECRETQ2' '/api/brief?lang=en&q=SECRETQ3&q=SECRETQ4' \
    '/mcp/scoped?q=SECRETQ5' '/v/scoped/?q=SECRETQ6'; do
    curl -s -o /dev/null -H 'X-Note: SECRETH1' "http://127.0.0.1:$CP$path" || true
  done
  # A page on the site asking, and a health check with the site's origin: what idle stop reads.
  curl -s -o /dev/null -H 'Origin: https://edgewise.manideep.info' "http://127.0.0.1:$CP/api/brief?q=SECRETQ7&mark=ask" || true
  curl -s -o /dev/null -H 'Origin: https://edgewise.manideep.info' "http://127.0.0.1:$CP/api/live/health?mark=health" || true
  # Request targets sent byte for byte (curl would tidy them). The first is the one the old "query" filter
  # logged whole: Go cannot parse it, the server takes it, and an upstream reads its q. The last has a bad
  # escape in its path, which Go's server refuses with a 400 before Caddy sees it, so it has no line.
  RAW=("http://127.0.0.1:$CP/api/brief?q=SECRETR1#%zz" '/api/brief?q=SECRETR2#%zz' '/api/brief?lang=en#%zz&q=SECRETR3'
    '/api/brief?a=1;q=SECRETR4' '/api/brief?Q=SECRETR5&lang=en' '/api/brief?q=x&q=SECRETR6' '/api/brief%3Fq=SECRETR7'
    '/api/brief?x=%3Fq%3DSECRETR8' '/api/brief?q=%zzSECRETR9' '/api/compare/status?probe=ops&q=SECRETR10#%zz'
    '/api/brief%3%3f?q=SECRETR11')
  python3 - "$CP" "${RAW[@]}" >"$C/raw.out" <<'PY'
import socket, sys
port = int(sys.argv[1])
for target in sys.argv[2:]:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode())
        reply = b""
        while chunk := s.recv(65536):
            reply += chunk
    print(reply.split(b" ", 2)[1].decode())
PY
  sleep 1; kill "$caddy_pid" 2>/dev/null || true; wait "$caddy_pid" 2>/dev/null || true
  check "  ten odd targets passed on to a service (502: it is down), the bad path refused (400)" \
    test "$(tr '\n' ' ' <"$C/raw.out")" = "502 502 502 502 502 502 502 502 502 502 400 "
  python3 "$HERE/test-log-uri.py" "$CF" rewrite "${RAW[@]:0:10}" >"$C/raw.want" || true
  check "  Caddy logged each as the rule says (http://127.0.0.1:$CP/api/brief, ..., /api/compare/status?probe=ops)" python3 -c '
import json, sys
uris = [json.loads(l)["request"]["uri"] for l in open(sys.argv[1]) if l.strip()]
want = open(sys.argv[2]).read().splitlines()
assert uris[-len(want):] == want, (uris[-len(want):], want)' "$C/access.log" "$C/raw.want"
  check "  five requests are in the access log" test "$(grep -c '"uri"' "$C/access.log" 2>/dev/null || echo 0)" -ge 5
  check "  the rest of the URI stays (/api/brief?lang=en)" hasf '"uri":"/api/brief?lang=en"' "$C/access.log"
  check "  no question and no header in the access log" lacks "SECRET" "$C/access.log"
  check "  Caddy's own log wrote the failed requests" test "$(grep -c 'error' "$C/stderr.log" 2>/dev/null || echo 0)" -ge 5
  check "  no question and no header there either" lacks "SECRET" "$C/stderr.log"
  check "  /api/brief and /mcp/* went to the live service's port, /v/* to the relay's" bash -c "grep -q '127.0.0.1:$DEAD_LIVE' '$C/stderr.log' && grep -q '127.0.0.1:$DEAD_APP' '$C/stderr.log'"
  check "  the Ask's line carries the page's origin (live.caddy), and no other line has a header" python3 -c '
import json, sys
lines = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
ask = [e for e in lines if e["request"]["uri"] == "/api/brief?mark=ask"]
assert len(ask) == 1 and ask[0].get("origin") == "https://edgewise.manideep.info", ask
assert all("headers" not in e["request"] for e in lines)' "$C/access.log"
  idle_scene 20; cp "$C/access.log" "$I/access.log"; idle
  check "  idle stop reads Caddy's own lines: the Ask counts, stays on" kept
  idle_scene 20; grep -v 'mark=ask' "$C/access.log" >"$I/access.log"; idle
  check "  without the Ask, the same log (health with the site's origin, no-origin requests): stops" stopped
else
  echo "  skip  caddy validate and the log run: caddy is not installed (brew install caddy); the static checks above ran"
fi

echo "== provision's live section (LIVE=on and off), with stand-ins"
PL="$WORK/prov-live"; mkdir -p "$PL/units" "$PL/routes" "$PL/opt/releases" "$PL/bin"
sed -n '/^# ---- the live service/,/^# ---- Caddy config/p' "$GCP/vm/provision.sh" |
  sed -e "s|/etc/systemd/system|$PL/units|g" -e "s|/etc/caddy/routes.d|$PL/routes|g" -e "s|/opt/edgewise|$PL/opt|g" >"$PL/section.sh"
# The health URL says ready when $PL/ready exists, or from the Nth call on when $PL/ready-at holds N.
cat >"$PL/bin/curl" <<EOF
#!/usr/bin/env bash
echo >>"$PL/curl-calls"
if [[ -e "$PL/ready" ]] || { [[ -e "$PL/ready-at" ]] && (( \$(wc -l <"$PL/curl-calls") >= \$(cat "$PL/ready-at") )); }; then
  printf '{"ok": true, "ready": true, "world": "v2"}'
else
  printf '{"ok": true, "ready": false, "world": "v2"}'
fi
EOF
chmod +x "$PL/bin/curl"
# Two releases, laid out as release.sh lays them out: one with the live service's code, one from before it.
mkdir -p "$PL/opt/releases/with-live/app/src/edgewise/runner" "$PL/opt/releases/before-live/app/src/edgewise/runner"
touch "$PL/opt/releases/with-live/app/src/edgewise/runner/live.py" "$PL/opt/releases/before-live/app/src/edgewise/runner/compare.py"
on_release() { ln -sfn "$PL/opt/releases/$1" "$PL/opt/current"; }
LIVE_WAIT_DEFAULT="$(sed -n 's/^: "[$]{LIVE_WAIT_SECONDS:=\([0-9]*\)}"$/\1/p' "$GCP/vm/provision.sh")"
prov_live() {  # prov_live on|off: run the section as provision would, its wait on a fake clock (SECONDS unset: only sleep moves it)
  : >"$PL/systemctl.log"; : >"$PL/curl-calls"
  env PATH="$PL/bin:$PATH" LIVE="$1" bash -c "
    set -Eeuo pipefail
    HERE='$GCP/vm' DOMAIN=edgewise-api.manideep.info LIVE_PORT=8850 LIVE_WAIT_SECONDS=$LIVE_WAIT_DEFAULT
    say() { echo \"\$*\"; }
    render() { sed -e \"s|@DOMAIN@|\$DOMAIN|g\" -e \"s|@LIVE_PORT@|\$LIVE_PORT|g\" -e 's|@LIVE_MEMORY_HIGH@|1013M|g' -e 's|@LIVE_MEMORY_MAX@|1192M|g' -e 's|@LIVE_ORIGIN_ARGS@| --origin https://example.org|g' \"\$1\"; }
    systemctl() { echo \"\$*\" >>'$PL/systemctl.log'; }
    unset SECONDS; SECONDS=0; sleep() { SECONDS=\$((SECONDS + \${1%.*})); }
    . '$PL/section.sh'" >"$PL/out" 2>&1
}
live_on() {  # the unit enabled and never turned off, the route in place
  [[ -f "$PL/routes/10-live.caddy" ]] && grep -qx 'enable edgewise-live.service' "$PL/systemctl.log" && ! grep -q '^disable' "$PL/systemctl.log"
}
prov_live on
check "LIVE=on before any release: the unit is installed and enabled, the route is on, nothing restarted" bash -c "
  [[ -f '$PL/units/edgewise-live.service' && -f '$PL/routes/10-live.caddy' ]] && grep -qx 'enable edgewise-live.service' '$PL/systemctl.log' && ! grep -q restart '$PL/systemctl.log' && grep -q 'no release yet' '$PL/out'"
check "  the rendered unit and route have no @MARKER@ left, and the route names the port" bash -c "
  ! cat '$PL/units/edgewise-live.service' '$PL/routes/10-live.caddy' | grep -v '^#' | grep -q '@[A-Z_]*@' && grep -qF '127.0.0.1:8850' '$PL/routes/10-live.caddy'"
check "  LIVE_ORIGINS become --origin flags on the ExecStart line" hasf "--mcp-per-minute 60 --origin https://example.org" "$PL/units/edgewise-live.service"
on_release with-live; touch "$PL/ready"; rm -f "$PL/routes/10-live.caddy"
prov_live on
check "LIVE=on with a release that has its code, ready at once: restarted, route on, says ready" bash -c "
  grep -qx 'restart edgewise-live.service' '$PL/systemctl.log' && [[ -f '$PL/routes/10-live.caddy' ]] && grep -qF 'ready (\"ready\": true) after about 0s' '$PL/out'"
rm -f "$PL/ready"; echo 40 >"$PL/ready-at"
prov_live on
check "  ready 39 s after the restart: route on, says so, and waits no longer" bash -c "
  grep -q 'after about 39s' '$PL/out' && ! grep -q 'still loading' '$PL/out' && [[ \$(wc -l <'$PL/curl-calls') == 41 ]]"
rm -f "$PL/ready-at"
prov_live on
check "  never ready within the wait ($LIVE_WAIT_DEFAULT s, on a fake clock): the unit and the route stay on" live_on
check "  and it says so: still loading, the unit stays on, the health timer's 300 s, where to look" bash -c "
  grep -q 'still loading after ${LIVE_WAIT_DEFAULT}s' '$PL/out' && grep -q 'its unit stays on and its route too' '$PL/out' && grep -q 'gives it 300 s from its start' '$PL/out' && grep -qF './ops.sh logs live' '$PL/out'"
check "  the wait only reports, and ends: one health call a second for $LIVE_WAIT_DEFAULT s, and one more" test "$(wc -l <"$PL/curl-calls")" = $((LIVE_WAIT_DEFAULT + 2))
check "  the 300 s it names is the health timer's warm-up" grep -qxF "LIVE_WARM_SECONDS=\"\${LIVE_WARM_SECONDS:-300}\"" "$GCP/vm/edgewise-healthcheck"
on_release before-live; touch "$PL/ready"
prov_live on
check "LIVE=on with a release from before the live service: route off, unit off, nothing waited for" bash -c "
  [[ ! -e '$PL/routes/10-live.caddy' ]] && grep -qx 'disable --now edgewise-live.service' '$PL/systemctl.log' && ! grep -q '^enable' '$PL/systemctl.log' && [[ ! -s '$PL/curl-calls' ]]"
check "  and it says why: the release, the missing file, what to do" bash -c "
  grep -qF 'OFF. The release on the VM ($PL/opt/releases/before-live) has no live service code' '$PL/out' && grep -qF 'no app/src/edgewise/runner/live.py' '$PL/out' && grep -qF 'then run ./provision.sh again' '$PL/out'"
on_release with-live; prov_live on; prov_live off
check "LIVE=off: the route goes (the relay has /mcp/* again) and the unit stops" bash -c "
  [[ ! -e '$PL/routes/10-live.caddy' ]] && grep -qx 'disable --now edgewise-live.service' '$PL/systemctl.log' && ! grep -q '^enable' '$PL/systemctl.log'"
check "provision looks for the live code where release.sh puts the source tree (releases/<id>/app), and it is there" bash -c "
  grep -qx 'LIVE_CODE=/opt/edgewise/current/app/src/edgewise/runner/live.py' '$GCP/vm/provision.sh' && grep -qF '/opt/edgewise/releases/<id>/app      the extracted source tree' '$GCP/vm/release.sh' && [[ -f '$REPO/src/edgewise/runner/live.py' ]]"
mkdir -p "$WORK/state-on" "$WORK/state-off"
touch "$WORK/state-on/res-compute_instances:edgewise" "$WORK/state-on/res-compute_addresses:edgewise-ip"
touch "$WORK/state-off/res-compute_instances:edgewise" "$WORK/state-off/res-compute_addresses:edgewise-ip"
FAKE_STATE="$WORK/state-on" "$GCP/provision.sh" >"$WORK/prov-on.out" 2>&1 || cat "$WORK/prov-on.out"
check "laptop provision passes LIVE, LIVE_PORT and LIVE_ORIGINS (default on, 8850)" hasf "LIVE='on' LIVE_PORT='8850' LIVE_ORIGINS=''" "$WORK/state-on/calls.log"
LIVE=off FAKE_STATE="$WORK/state-off" "$GCP/provision.sh" >"$WORK/prov-off.out" 2>&1 || cat "$WORK/prov-off.out"
check "  and LIVE='off' when set so" hasf "LIVE='off' LIVE_PORT='8850'" "$WORK/state-off/calls.log"
live_refused() {  # live_refused <VAR=value> <what the message names>
  if env "$1" "$GCP/ops.sh" status --dry-run >"$WORK/ref.out" 2>&1; then return 1; fi
  grep -q "$2" "$WORK/ref.out"
}
check "refused: LIVE=maybe" live_refused LIVE=maybe "LIVE is on or off"
check "refused: LIVE_PORT the runner's port" live_refused LIVE_PORT=8840 "LIVE_PORT must be"
check "refused: LIVE_ORIGINS with plain http" live_refused LIVE_ORIGINS=http://example.org "LIVE_ORIGINS is a comma list"
check "refused: an ALERT_EMAIL that is not one address" live_refused "ALERT_EMAIL=a@b.co,c@d.co" "ALERT_EMAIL is one email address"

echo "== release.sh restarts and waits for the live service"
R="$GCP/vm/release.sh"
check "release: the live service restarts with the others when enabled" hasf "if live_enabled; then \"\$SYSTEMCTL\" restart edgewise-live.service || return 1; fi" "$R"
check "release: and must say ready on /api/live/health (its own wait, LIVE_WAIT_SECONDS)" bash -c "
  grep -qF '\"\$LIVE_BASE/api/live/health\"' '$R' && grep -qF '\"ready\": *true' '$R' && grep -qF 'LIVE_WAIT_SECONDS:-' '$R'"
live_wait_default="$(sed -n 's/.*[$]{LIVE_WAIT_SECONDS:-\([0-9]*\)}.*/\1/p' "$R")"
live_warm="$(sed -n 's/^LIVE_WARM_SECONDS="[$]{LIVE_WARM_SECONDS:-\([0-9]*\)}"$/\1/p' "$GCP/vm/edgewise-healthcheck")"
check "release: its live wait by default ($live_wait_default s) is the health timer's warm-up for it ($live_warm s)" \
  bash -c "[[ -n '$live_wait_default' && '$live_wait_default' == '$live_warm' && '$live_wait_default' -ge 240 ]]"
check "release: a failed first release stops it too" hasf "if live_enabled; then \"\$SYSTEMCTL\" stop edgewise-live.service || true; fi" "$R"
check "release: a store-only release restarts it too (one restart path for both)" bash -c "
  [[ \$(grep -c 'restart_service' '$R') -ge 3 ]] && ! grep -q 'STORES_ONLY.*restart' '$R'"
# Behaviour: release.sh's restart and wait, with stand-ins, on a fake clock (SECONDS unset, so only sleep moves it), with
# the script's own defaults for both waits. The relay answers at once; the live service says ready from its
# Nth health call on ($RB/ready-at holds N; none: never). The check polls once a second, so the Nth call is
# at second N-1.
RB="$WORK/rel-live"; mkdir -p "$RB/bin"
cat >"$RB/bin/systemctl" <<EOF
#!/usr/bin/env bash
echo "\$*" >>"$RB/systemctl.log"
[[ "\$1" != is-enabled || "\$3" == edgewise-live.service ]]
EOF
cat >"$RB/bin/curl" <<EOF
#!/usr/bin/env bash
url="\${*: -1}"
case "\$url" in
  */api/live/health)
    echo >>"$RB/live-calls"
    if [[ -e "$RB/ready-at" ]] && (( \$(wc -l <"$RB/live-calls") >= \$(cat "$RB/ready-at") )); then
      printf '{"ok": true, "ready": true}'
    else
      printf '{"ok": true, "ready": false}'
    fi ;;
  */mcp/scoped) printf '{"result":{}}' ;;
  */api/viewer) printf 200 ;;
  *) ;;
esac
EOF
chmod +x "$RB/bin/systemctl" "$RB/bin/curl"
sed -n '/^wait_healthy() {/,/^}/p; /^runner_enabled()/p; /^live_enabled()/p; /^restart_service() {/,/^}/p' "$R" >"$RB/funcs.sh"
rel_wait() {  # rel_wait [<ready from this many seconds after the restart>]
  : >"$RB/systemctl.log"; : >"$RB/live-calls"; rm -f "$RB/ready-at"
  if [[ -n "${1:-}" ]]; then echo $(($1 + 1)) >"$RB/ready-at"; fi
  env PATH="$RB/bin:$PATH" bash -c "
    SYSTEMCTL=systemctl DOMAIN=edgewise-api.manideep.info BASE=http://127.0.0.1:8820 RUNNER_BASE=http://127.0.0.1:8840
    LIVE_BASE=http://127.0.0.1:8850
    log() { echo \"\$*\"; }
    unset SECONDS; SECONDS=0; sleep() { SECONDS=\$((SECONDS + \${1%.*})); }
    . '$RB/funcs.sh'
    restart_service && wait_healthy" >"$RB/out" 2>&1
}
if rel_wait; then rw_rc=0; else rw_rc=$?; fi
check "  a live service that never says ready fails the release's health check, and the log says after how long" bash -c "
  [[ $rw_rc != 0 ]] && grep -qx 'the live service did not say ready on /api/live/health within ${live_wait_default}s' '$RB/out'"
check "  it asked once a second for $live_wait_default s (the first release's slow start on 2 vCPUs has that long)" test "$(wc -l <"$RB/live-calls")" = $((live_wait_default + 1))
check "  after restarting edgewise, the runner and the live service" bash -c "grep -qx 'restart edgewise.service' '$RB/systemctl.log' && grep -qx 'restart edgewise-live.service' '$RB/systemctl.log'"
for at in 121 200 $((live_wait_default - 1)); do
  if rel_wait "$at"; then rw_rc=0; else rw_rc=$?; fi
  check "  ready $at s after the restart (the old wait gave up at 120 s): the release passes" bash -c "[[ $rw_rc == 0 ]] && [[ \$(wc -l <'$RB/live-calls') == $((at + 1)) ]]"
done

echo "== the health check watches the live service (stand-ins for systemctl, curl, logger and flock)"
H="$WORK/health"; mkdir -p "$H/bin" "$H/state" "$H/root/current"
sed -e 's|@DOMAIN@|edgewise-api.manideep.info|g' -e 's|@APP_PORT@|8820|g' -e 's|@RUNNER_PORT@|8840|g' -e 's|@LIVE_PORT@|8850|g' \
  "$GCP/vm/edgewise-healthcheck" >"$H/check"
cat >"$H/bin/systemctl" <<EOF
#!/usr/bin/env bash
unit="\${*: -1}"
case "\$1" in
  is-active) [[ "\$unit" != edgewise-live.service || -e "$H/live-active" ]] ;;
  is-enabled) [[ "\$unit" == edgewise-live.service ]] ;;
  show) cat "$H/started" ;;
  *) echo "\$*" >>"$H/systemctl.log" ;;
esac
EOF
cat >"$H/bin/curl" <<EOF
#!/usr/bin/env bash
echo "\$*" >>"$H/curl.log"
case "\${*: -1}" in
  */api/live/health) [[ -e "$H/live-down" ]] && exit 7; cat "$H/live-body" ;;
esac
exit 0
EOF
printf '#!/usr/bin/env bash\necho "$*" >>"%s/logger.log"\n' "$H" >"$H/bin/logger"
printf '#!/usr/bin/env bash\n[[ ! -e "%s/locked" ]]\n' "$H" >"$H/bin/flock"
chmod +x "$H/bin/"*
touch "$H/systemctl.log" "$H/logger.log" "$H/curl.log"
echo "1000.00 3000.00" >"$H/uptime"
hc() {
  env PATH="$H/bin:$PATH" EDGEWISE_HEALTH_STATE="$H/state" EDGEWISE_LOCK="$H/lock" EDGEWISE_ROOT="$H/root" PROC_UPTIME="$H/uptime" \
    EDGEWISE_ANSWERS_DIR="${HC_ANSWERS:-$H/answers}" ANSWERS_AS= bash "$H/check"
}
misses() { cat "$H/state/edgewise-health.edgewise-live.misses" 2>/dev/null || echo 0; }
touch "$H/live-active"; echo 600000000 >"$H/started"   # active since 600 s after boot: 400 s ago
printf '{"ok": true, "ready": true, "world": "v2"}' >"$H/live-body"
hc
check "ready: no miss" test "$(misses)" = 0
check "  it asked with the public name (the service answers no other Host)" hasf "-H Host: edgewise-api.manideep.info http://127.0.0.1:8850/api/live/health" "$H/curl.log"
touch "$H/live-down"; hc; hc
check "no answer twice: two misses, no restart yet" bash -c "[[ \$(cat '$H/state/edgewise-health.edgewise-live.misses') == 2 && \$(grep -c '^restart edgewise-live.service$' '$H/systemctl.log' 2>/dev/null) == 0 ]]"
check "  each miss is in the journal" hasf "no answer from http://127.0.0.1:8850/api/live/health (miss 2 of 3)" "$H/logger.log"
hc
check "the third miss in a row restarts it, and the count starts again" bash -c "[[ \$(grep -c '^restart edgewise-live.service$' '$H/systemctl.log') == 1 && \$(cat '$H/state/edgewise-health.edgewise-live.misses') == 0 ]]"
rm -f "$H/live-down"; printf '{"ok": true, "ready": false, "world": "v2"}' >"$H/live-body"; echo 940000000 >"$H/started"
before_log="$(wc -l <"$H/logger.log")"
hc; hc; hc
check "warming (\"ready\": false) 60 s after a start: not a miss" bash -c "[[ \$(grep -c '^restart edgewise-live.service$' '$H/systemctl.log') == 1 && \$(wc -l <'$H/logger.log') == $before_log ]]"
echo 600000000 >"$H/started"
hc; hc; hc
check "still not ready 400 s after a start: three misses restart it" bash -c "[[ \$(grep -c '^restart edgewise-live.service$' '$H/systemctl.log') == 2 ]] && grep -q 'still says it is not ready (miss 3 of 3)' '$H/logger.log'"
rm -f "$H/live-active"; hc
check "a unit that is not active is a miss" hasf "edgewise-live.service is not active (miss 1 of 3)" "$H/logger.log"
touch "$H/live-active" "$H/locked"; : >"$H/curl.log"; hc
check "while a release holds the lock it does nothing" test ! -s "$H/curl.log"
rm -f "$H/locked"; hc
check "the public service is still checked on /health" hasf "http://127.0.0.1:8820/health" "$H/curl.log"
check "no query string in anything it logged" lacks '\?' "$H/logger.log"

echo "== the health check keeps the live service's answer files to the newest 2,000"
# Why pruning breaks no question, as the code stands: an answer ends its question, why refuses an id it
# cannot find, and an answer id is 16 hex digits (the only names the prune removes).
check "walker: writing an answer ends its question; why says \"Unknown answer id\" for a missing one" bash -c "
  grep -A3 'provenance.save(self._answers, record)' '$REPO/src/edgewise/walker.py' | grep -q 's.ended = True' && grep -qF 'Unknown answer id' '$REPO/src/edgewise/walker.py'"
check "  answer ids are 16 hex digits (secrets.token_hex(8)), in answers/ under the live service's home" bash -c "
  grep -qF 'return secrets.token_hex(8)' '$REPO/src/edgewise/provenance.py' && grep -qF 'home = Home(state / \"home\")' '$REPO/src/edgewise/runner/live.py' && grep -qF 'return self.gate.home.root / \"answers\"' '$REPO/src/edgewise/walker.py' && grep -qx -- '  --state /var/lib/edgewise-live \\\\' '$GCP/vm/edgewise-live.service.tmpl'"
check "  the health check's folder, count and user: /var/lib/edgewise-live/home/answers, 2000, edgewise" bash -c "
  grep -qxF 'ANSWERS_DIR=\"\${EDGEWISE_ANSWERS_DIR:-/var/lib/edgewise-live/home/answers}\"' '$GCP/vm/edgewise-healthcheck' && grep -qxF 'ANSWERS_KEEP=\"\${ANSWERS_KEEP:-2000}\"' '$GCP/vm/edgewise-healthcheck' && grep -qxF 'ANSWERS_AS=\"\${ANSWERS_AS-runuser -u edgewise --}\"' '$GCP/vm/edgewise-healthcheck'"
# 2,005 answers a minute apart (the oldest ten days back), and beside them, older than all of them, things
# that are not answers: an upper-case name, 15 digits, a backup, a write in progress, a note, a folder named
# like an answer, and a link named like an answer that points outside the folder.
mkdir -p "$H/answers" "$H/outside"
python3 - "$H/answers" "$H/outside" <<'PY'
import hashlib, os, sys, time
folder, outside = sys.argv[1], sys.argv[2]
start = time.time() - 10 * 86400
for i in range(2005):
    path = os.path.join(folder, hashlib.sha256(str(i).encode()).hexdigest()[:16] + ".json")
    with open(path, "w") as f:
        f.write('{"answer_id": "%d"}' % i)
    os.utime(path, (start + 60 * i, start + 60 * i))
decoys = ["ABCDEF0123456789.json", "0123456789abcde.json", "0123456789abcdef.json.bak",
          ".0123456789abcdef.json.k2j3h4.tmp", "notes.txt"]
for name in decoys:
    open(os.path.join(folder, name), "w").close()
os.mkdir(os.path.join(folder, "fedcba9876543210.json"))
target = os.path.join(outside, "keep.json")
open(target, "w").close()
os.symlink(target, os.path.join(folder, "aaaaaaaaaaaaaaaa.json"))
for name in decoys + ["fedcba9876543210.json"]:
    os.utime(os.path.join(folder, name), (start - 86400, start - 86400))
os.utime(target, (start - 86400, start - 86400))
PY
oldest="$(python3 -c 'import hashlib; print(" ".join(hashlib.sha256(str(i).encode()).hexdigest()[:16] + ".json" for i in range(6)))')"
answers() { find "$1" -maxdepth 1 -type f -name '????????????????.json' | grep -cE '/[0-9a-f]{16}\.json$'; }
printf '{"ok": true, "ready": true, "world": "v2"}' >"$H/live-body"; : >"$H/logger.log"
hc
check "2,005 answers: the 5 oldest go, 2,000 stay" test "$(answers "$H/answers")" = 2000
check "  exactly the 5 oldest; the sixth oldest stays" bash -c "
  for f in ${oldest% *}; do [[ ! -e '$H/answers/'\$f ]] || exit 1; done; [[ -f '$H/answers/${oldest##* }' ]]"
check "  nothing else is touched: other names, a write in progress, a folder, a link, the file it points to" bash -c "
  cd '$H/answers' && [[ -f ABCDEF0123456789.json && -f 0123456789abcde.json && -f 0123456789abcdef.json.bak && -f .0123456789abcdef.json.k2j3h4.tmp && -f notes.txt && -d fedcba9876543210.json && -L aaaaaaaaaaaaaaaa.json && -f '$H/outside/keep.json' ]]"
check "  the journal says how many went, in one line" bash -c "
  grep -qxF -- '-t edgewise-health removed the 5 oldest answer file(s) from $H/answers; the newest 2000 stay' '$H/logger.log' && [[ \$(wc -l <'$H/logger.log') == 1 ]]"
: >"$H/logger.log"; hc
check "at 2,000 it removes nothing, and says nothing" bash -c "[[ \$(find '$H/answers' -maxdepth 1 -type f | grep -cE '/[0-9a-f]{16}\.json\$') == 2000 && ! -s '$H/logger.log' ]]"
for i in 1 2 3; do printf '{}' >"$H/answers/$(printf 'b%015d' "$i").json"; done
ln -s "$H/answers" "$H/answers-link"
HC_ANSWERS="$H/answers-link" hc
check "a folder reached through a link is left alone (2,003 answers stay)" test "$(answers "$H/answers")" = 2003
if HC_ANSWERS="$H/no-such-folder" hc; then hc_rc=0; else hc_rc=$?; fi
check "no answers folder yet (the live service never answered): nothing to do, no error" bash -c "[[ $hc_rc == 0 && ! -e '$H/no-such-folder' ]]"
hc
check "new answers are never the ones removed: the 3 oldest go, the 3 just written stay" bash -c "
  [[ \$(find '$H/answers' -maxdepth 1 -type f | grep -cE '/[0-9a-f]{16}\.json\$') == 2000 ]] && for i in 1 2 3; do [[ -f '$H/answers/'\$(printf 'b%015d' \$i).json ]] || exit 1; done"
touch "$H/locked"; for i in 4 5; do printf '{}' >"$H/answers/$(printf 'b%015d' "$i").json"; done; hc; rm -f "$H/locked"
check "while a release holds the lock it removes nothing either" test "$(answers "$H/answers")" = 2002
hc
check "  and the next run after it does (2,000)" test "$(answers "$H/answers")" = 2000

echo "== ops.sh: status, logs live and the uptime alert"
"$GCP/ops.sh" status --dry-run >"$WORK/st.out" 2>&1 || true
check "status shows the live service: active, memory and ready" bash -c "grep -qF 'systemctl is-active edgewise-live' '$WORK/st.out' && grep -qF 'MemoryCurrent --value edgewise-live' '$WORK/st.out' && grep -qF '/api/live/health' '$WORK/st.out'"
check "  and whether its route is on" hasf "test -e /etc/caddy/routes.d/10-live.caddy" "$WORK/st.out"
"$GCP/ops.sh" logs live --dry-run >"$WORK/ll.out" 2>&1 || true
check "logs live reads its journal" hasf "journalctl -u edgewise-live -n 200" "$WORK/ll.out"
check "help lists uptime" bash -c "'$GCP/ops.sh' help 2>&1 | grep -q 'uptime set'"
for args in "uptime set --email ops@example.com" "uptime status" "uptime clear" "uptime test"; do
  # shellcheck disable=SC2086 # the words are the arguments
  if FAKE_STATE="$WORK/up-dry" "$GCP/ops.sh" $args --dry-run >"$WORK/up-dry.out" 2>&1; then rc=0; else rc=$?; fi
  check "ops $args --dry-run: runs, calls gcloud never" bash -c "[[ $rc == 0 ]] && test ! -e '$WORK/up-dry/calls.log'"
done
FAKE_STATE="$WORK/up-dry" "$GCP/ops.sh" uptime set --email ops@example.com --dry-run >"$WORK/up-dry.out" 2>&1 || true
check "  the dry run shows the whole plan" bash -c "grep -q 'channels create' '$WORK/up-dry.out' && [[ \$(grep -c 'monitoring uptime create' '$WORK/up-dry.out') == 5 ]] && grep -q 'policies create' '$WORK/up-dry.out'"
check "uptime set refuses with no address" bash -c "! ALERT_EMAIL= '$GCP/ops.sh' uptime set --dry-run"
check "uptime set refuses a bad address" bash -c "! '$GCP/ops.sh' uptime set --email 'not an address' --dry-run"
U="$WORK/up"; export FAKE_STATE="$U"
"$GCP/ops.sh" uptime set --email ops@example.com >"$WORK/up1.out" 2>&1 || cat "$WORK/up1.out"
"$GCP/ops.sh" uptime set --email ops@example.com >"$WORK/up2.out" 2>&1 || cat "$WORK/up2.out"
check "uptime set twice: the Monitoring API enabled" has "services enable monitoring.googleapis.com" "$U/calls.log"
check "  one email channel, made once, for that address" bash -c "[[ \$(grep -c 'beta monitoring channels create' '$U/calls.log') == 1 ]] && grep -q -- '--type=email .*--channel-labels=email_address=ops@example.com' '$U/calls.log' && [[ \$(wc -l <'$U/mon-channels') == 1 ]]"
check "  five uptime checks, made once each" bash -c "[[ \$(grep -c 'monitoring uptime create' '$U/calls.log') == 5 && \$(wc -l <'$U/mon-checks') == 5 ]]"
check "  the live check: HTTPS, /api/live/health on DOMAIN, every 5 minutes, ready must be true" has "monitoring uptime create edgewise-live-health .*--resource-type=uptime-url --resource-labels=host=edgewise-api.manideep.info,project_id=edgewise-demo --protocol=https --path=/api/live/health --validate-ssl=true --status-classes=2xx --matcher-content=\"ready\": \\*true --matcher-type=matches-regex --period=5 --timeout=10" "$U/calls.log"
check "  the fence check: /api/fence on DOMAIN, every 5 minutes, reached must be 0" has "monitoring uptime create edgewise-fence-reached .*--resource-labels=host=edgewise-api.manideep.info,project_id=edgewise-demo --protocol=https --path=/api/fence --validate-ssl=true --status-classes=2xx --matcher-content=\"reached\": \\*0\\[,}\\] --matcher-type=matches-regex --period=5 --timeout=10" "$U/calls.log"
check "  its pattern passes the counts in the service's compact JSON with reached 0, fails them with 1 or 10" python3 -c "
import re
r = re.compile(r'\"reached\": *0[,}]')
ok = '{\"since\":null,\"attempts\":3,\"by_link\":{\"ask\":3,\"mcp_scoped\":0},\"visitors\":2,\"reached\":0,\"naming_leadership\":0}'
assert r.search(ok) and r.search('{\"reached\":0}')
assert not r.search(ok.replace('\"reached\":0', '\"reached\":1')) and not r.search(ok.replace('\"reached\":0', '\"reached\":10'))
"
check "  the relay check: /health, ok must be true" has "monitoring uptime create edgewise-relay-health .*--path=/health .*--matcher-content=\"ok\": \\*true .*--period=5" "$U/calls.log"
check "  the runner check: /api/compare/health on DOMAIN, ok must be true" has "monitoring uptime create edgewise-runner-health .*--resource-labels=host=edgewise-api.manideep.info,project_id=edgewise-demo .*--path=/api/compare/health .*--matcher-content=\"ok\": \\*true .*--period=5" "$U/calls.log"
check "  the site check: the page on SITE_DOMAIN must name Edgewise" has "monitoring uptime create edgewise-site .*--resource-labels=host=edgewise.manideep.info,project_id=edgewise-demo --protocol=https --path=/ .*--matcher-content=<title>Edgewise .*--period=5" "$U/calls.log"
check "  no check sends a question to /api/brief (it would count as a visitor)" lacks "uptime create .*--path=/api/brief" "$U/calls.log"
check "  one alert policy, made once, sending to that channel; the second run updates it" bash -c "
  [[ \$(grep -c 'monitoring policies create' '$U/calls.log') == 1 && \$(wc -l <'$U/mon-policies') == 1 ]] &&
  grep -q -- '--display-name=edgewise uptime --notification-channels=projects/edgewise-demo/notificationChannels/1000' '$U/calls.log' &&
  grep -q 'policies update projects/edgewise-demo/alertPolicies/1000 .*--set-notification-channels=projects/edgewise-demo/notificationChannels/1000' '$U/calls.log'"
check "  the policy: valid JSON; check_passed on DOMAIN's checks; 2 regions or more failing for a minute; closes itself" python3 -c "
import json, sys
p = json.load(open('$U/mon-policy.json'))
c = p['conditions'][0]['conditionThreshold']
a = c['aggregations'][0]
assert 'uptime_check/check_passed' in c['filter'] and 'resource.label.host=\"edgewise-api.manideep.info\"' in c['filter']
assert 'resource.label.host=\"edgewise.manideep.info\"' in c['filter']
assert a['crossSeriesReducer'] == 'REDUCE_COUNT_FALSE' and a['groupByFields'] == ['metric.label.check_id']
assert c['comparison'] == 'COMPARISON_GT' and c['thresholdValue'] == 1 and c['duration'] == '60s'
assert p['alertStrategy']['autoClose'] == '1800s' and p['combiner'] == 'OR'
"
UPTIME_POLL_SECONDS=0 "$GCP/ops.sh" uptime test >"$WORK/up-test.out" 2>&1 || cat "$WORK/up-test.out"
check "uptime test: a 1-minute check on /health that can never pass" has "monitoring uptime create edgewise-uptime-test .*--path=/health .*--matcher-content=edgewise-uptime-test-never-in-the-body .*--period=1" "$U/calls.log"
check "  it waits for the alert and says when it opened" hasf "the alert opened after" "$WORK/up-test.out"
check "  the test check is gone afterwards, the real five stay" bash -c "! grep -q edgewise-uptime-test '$U/mon-checks' && [[ \$(wc -l <'$U/mon-checks') == 5 ]]"
rm -f "$U/mon-looks"
if FAKE_ALERT_AFTER=999 UPTIME_POLL_SECONDS=0 UPTIME_TEST_MINUTES=0 "$GCP/ops.sh" uptime test >"$WORK/up-none.out" 2>&1; then up_rc=0; else up_rc=$?; fi
check "uptime test with no alert: fails, says so, and still removes its check" bash -c "[[ $up_rc != 0 ]] && grep -q 'no alert opened' '$WORK/up-none.out' && ! grep -q edgewise-uptime-test '$U/mon-checks'"
"$GCP/ops.sh" uptime status >"$WORK/up-st.out" 2>&1 || true
check "uptime status lists the checks, the policy, the channel and open alerts" bash -c "grep -q 'uptime list-configs' '$U/calls.log' && grep -q 'policies list' '$U/calls.log' && grep -q 'alerts list' '$U/calls.log'"
"$GCP/ops.sh" uptime clear >"$WORK/up-clr.out" 2>&1 || cat "$WORK/up-clr.out"
check "uptime clear: the policy, every check and the channel are gone" bash -c "[[ ! -s '$U/mon-policies' && ! -s '$U/mon-checks' && ! -s '$U/mon-channels' ]]"
export FAKE_STATE="$WORK/state"

echo "== after a release: the live service from the outside"
printf '{"ok":true,"live":true}' >"$WORK/compare-health"
printf '{"ok": true, "ready": true, "world": "v2"}' >"$WORK/live-health"; echo 200 >"$WORK/live-code"
PATH="$WORK/curlbin:$PATH" "$GCP/update.sh" --store "demo=$store" >"$WORK/upd-l1.out" 2>&1 || cat "$WORK/upd-l1.out"
check "says the live service is ready, with its address" hasf "the live service is ready: https://edgewise-api.manideep.info/api/brief" "$WORK/upd-l1.out"
echo 404 >"$WORK/live-code"
PATH="$WORK/curlbin:$PATH" "$GCP/update.sh" --store "demo=$store" >"$WORK/upd-l2.out" 2>&1 || cat "$WORK/upd-l2.out"
check "a 404 there means its route is not on yet: run ./provision.sh" hasf "route is not on yet (/mcp/* is still on the relay): run ./provision.sh" "$WORK/upd-l2.out"

echo "== nothing secret in the tree"
check "no key-shaped strings in deploy/gcp" bash -c "! grep -rEI 'sk-ant-[A-Za-z0-9_-]{10,}|AIza[0-9A-Za-z_-]{20,}|BEGIN (RSA |EC )?PRIVATE KEY' '$GCP' --include='*' -l"

echo
printf '%d passed, %d failed\n' "$pass" "$fail"
[[ "$fail" == 0 ]]
