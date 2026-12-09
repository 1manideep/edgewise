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
VM_SCRIPTS=("$GCP"/vm/*.sh "$GCP"/vm/edgewise-healthcheck "$GCP"/vm/edgewise-idle-stop "$GCP"/vm/edgewise-runner-ctl)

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
check "provision passes the domain and nothing secret" has "DOMAIN='edgewise.manideep.info'" "$FAKE_STATE/calls.log"
check "provision passes the runner's settings by name" hasf "RUNNER='on' RUNNER_PORT='8840' RUNNER_SECRET_NAME='edgewise-claude-token' RUNNER_ORIGINS='' IDLE_STOP_MIN='0' CLAUDE_CODE_VERSION='2.1.340' CLAUDE_CODE_METHOD='npm' RELATE_VERSION='v1.5.0'" "$FAKE_STATE/calls.log"
check "no secret value ever appears in a gcloud call" bash -c "! grep -E 'sk-ant|api[_-]?key=|OAUTH_TOKEN=' '$FAKE_STATE/calls.log'"
tar -tzf "$FAKE_STATE/scp/vm.tar.gz" >"$WORK/vm.list" 2>/dev/null || : >"$WORK/vm.list"
for f in provision.sh install-relate.sh relate-allowed-signers install-claude-code.sh edgewise-runner.service.tmpl \
  runner.caddy edgewise-runner-ctl edgewise-idle-stop edgewise-idle-stop.service edgewise-idle-stop.timer \
  edgewise-healthcheck release.sh edgewise-fetch-secret Caddyfile.tmpl; do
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
  *) for a in "\$@"; do [[ "\$a" == "%{http_code}" ]] && printf 200; done ;;
esac
exit 0
EOF
chmod +x "$WORK/curlbin/curl"
printf '{"ok":true,"live":true}' >"$WORK/compare-health"
PATH="$WORK/curlbin:$PATH" "$GCP/update.sh" --store "demo=$store" >"$WORK/upd-live.out" 2>&1 || cat "$WORK/upd-live.out"
check "after a release: says the runner is live, with the page's base URL" hasf "the compare runner is live: https://edgewise.manideep.info/api/compare" "$WORK/upd-live.out"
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

echo "== idle stop (vm/edgewise-idle-stop), with a stand-in for poweroff"
I="$WORK/idle"; mkdir -p "$I"
idle() {  # idle: run the check on this folder's files; then  stopped  says whether it powered off
  rm -f "$I/stopped"
  IDLE_CONF="$I/conf" IDLE_UPTIME_FILE="$I/uptime" IDLE_ACTIVITY="$I/access.log $I/day.json" IDLE_WHO="cat $I/who" \
    IDLE_POWEROFF="touch $I/stopped" IDLE_LOG=true bash "$GCP/vm/edgewise-idle-stop"
}
stopped() { test -e "$I/stopped"; }
kept() { test ! -e "$I/stopped"; }
idle_scene() {  # the VM up 2 hours, nobody on it, the last request and run 30 minutes ago; IDLE_MIN as given
  printf 'IDLE_MIN=%s\n' "$1" >"$I/conf"; echo "7200.12 300.40" >"$I/uptime"; : >"$I/who"
  : >"$I/access.log"; : >"$I/day.json"; age "$I/access.log" 30; age "$I/day.json" 30
}
idle_scene 0; idle; check "off (0): never stops" kept
idle_scene 20; idle; check "20 minutes, nobody for 30: stops" stopped
idle_scene 20; : >"$I/access.log"; idle; check "a request a moment ago: stays on" kept
idle_scene 20; : >"$I/day.json"; idle; check "a compare run a moment ago: stays on" kept
idle_scene 20; echo "mani pts/0 2026-12-09 10:00" >"$I/who"; idle; check "someone logged in over SSH: stays on" kept
idle_scene 20; echo "600.00 10.00" >"$I/uptime"; idle; check "booted 10 minutes ago: stays on" kept
idle_scene 3; idle; check "a value under 5 minutes is ignored" kept
idle_scene 20; printf 'IDLE_MIN=$(touch %s/ran)\n' "$I" >"$I/conf"; idle; check "the setting file is read, never run" bash -c "test ! -e '$I/ran' && test ! -e '$I/stopped'"
idle_scene 20; rm -f "$I/access.log" "$I/day.json"; idle; check "no activity files at all, idle long enough: stops" stopped
check "the timer looks every minute, from 5 minutes after boot" bash -c "grep -q '^OnUnitActiveSec=1min$' '$GCP/vm/edgewise-idle-stop.timer' && grep -q '^OnBootSec=5min$' '$GCP/vm/edgewise-idle-stop.timer'"
check "provision writes the idle setting only once, and turns the timer on only at 5 minutes or more" bash -c "grep -qF 'if [[ ! -f /etc/edgewise/idle-stop.conf ]]; then' '$GCP/vm/provision.sh' && grep -qF '((\${idle_min:-0} >= 5))' '$GCP/vm/provision.sh'"

echo "== install-relate.sh: a signed SHA256SUMS, the binary's sha256, the version (stand-ins for curl and uname)"
R="$WORK/relate"; mkdir -p "$R/bin" "$R/dl/v1.5.0" "$R/kit"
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
printf '#!/bin/sh\ncase "$1" in -m) echo x86_64 ;; *) echo Linux ;; esac\n' >"$R/bin/uname"
chmod +x "$R/bin/curl" "$R/bin/uname"
release() {  # release <version the binary says> <signing key>: the files a release would have
  local d="$R/dl/v1.5.0"
  printf '#!/bin/sh\necho "Relate %s"\n' "$1" >"$d/relate-linux-amd64"
  (cd "$d" && shasum -a 256 relate-linux-amd64 >SHA256SUMS)
  rm -f "$d/SHA256SUMS.sig"
  ssh-keygen -q -Y sign -f "$2" -n relate-release "$d/SHA256SUMS" >/dev/null 2>&1
}
install_relate() { PATH="$R/bin:$PATH" RELATE_PREFIX="$R/$1" bash "$R/kit/install-relate.sh" >"$R/out" 2>&1; }
release v1.5.0 "$R/key"
check "a good release installs" install_relate opt
check "the installed binary is the pinned version" bash -c "[[ \"\$('$R/opt/bin/relate' --version)\" == 'Relate v1.5.0' ]]"
check "it says both checks passed" hasf "signature and sha256 checked" "$R/out"
n="$(lines "$R/curl.log")"
check "a second run finds it in place" install_relate opt
check "and downloads nothing" test "$(lines "$R/curl.log")" -eq "$n"
release v1.5.0 "$R/key"; printf 'tampered\n' >>"$R/dl/v1.5.0/relate-linux-amd64"
check "a binary changed after signing is refused" bash -c "! PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t1' bash '$R/kit/install-relate.sh'"
check "and nothing is installed" test ! -e "$R/t1/bin/relate"
(cd "$R/dl/v1.5.0" && shasum -a 256 relate-linux-amd64 >SHA256SUMS)
check "a SHA256SUMS rewritten to match it fails the signature" bash -c "PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t2' bash '$R/kit/install-relate.sh' 2>&1 | grep -q 'not Relate.s release key'"
check "and nothing is installed" test ! -e "$R/t2/bin/relate"
release v1.5.0 "$R/other"
check "a release signed by another key is refused" bash -c "PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t3' bash '$R/kit/install-relate.sh' 2>&1 | grep -q 'not Relate.s release key'"
check "  and nothing is installed" test ! -e "$R/t3/bin/relate"
release v1.4.9 "$R/key"
check "a signed binary that names another version is refused" bash -c "PATH='$R/bin:$PATH' RELATE_PREFIX='$R/t4' bash '$R/kit/install-relate.sh' 2>&1 | grep -q \"says 'Relate v1.4.9'\""
check "and nothing is installed" test ! -e "$R/t4/bin/relate"
rm -f "$R/dl/v1.5.0/SHA256SUMS.sig"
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
check "nobody but its owner may change it" bash -c "! find '$C/root/claude-code-2.1.340' -perm -g+w -o -perm -o+w | grep -q ."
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
printf '#!/bin/bash\nmkdir -p "$HOME/.local/bin"; ln -sf /bin/echo "$HOME/.local/bin/claude"\n' >"$C/install.sh"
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
    AS_RUNNER= RUNNER_HEALTH_URL="file://$X/health.json" bash "$GCP/vm/edgewise-runner-ctl" "$@" >"$X/out" 2>&1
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
for tmpl in edgewise-runner.service.tmpl runner.caddy edgewise-healthcheck; do
  missing=""
  for marker in $(grep -v '^#' "$GCP/vm/$tmpl" | grep -oE '@[A-Z_]+@' | sort -u); do
    grep -qF "s|$marker|" "$GCP/vm/provision.sh" || missing+=" $marker"
  done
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
check "health: the runner gets its own three-miss count when enabled" hasf 'check_unit edgewise-runner.service "http://127.0.0.1:${RUNNER_PORT}/api/compare/health"' "$GCP/vm/edgewise-healthcheck"
check "release: the runner restarts with the service" hasf 'if runner_enabled; then "$SYSTEMCTL" restart edgewise-runner.service' "$GCP/vm/release.sh"
check "release: and must answer its health check" hasf '"$RUNNER_BASE/api/compare/health"' "$GCP/vm/release.sh"

echo "== nothing secret in the tree"
check "no key-shaped strings in deploy/gcp" bash -c "! grep -rEI 'sk-ant-[A-Za-z0-9_-]{10,}|AIza[0-9A-Za-z_-]{20,}|BEGIN (RSA |EC )?PRIVATE KEY' '$GCP' --include='*' -l"

echo
printf '%d passed, %d failed\n' "$pass" "$fail"
[[ "$fail" == 0 ]]
