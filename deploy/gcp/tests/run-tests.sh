#!/usr/bin/env bash
# Tests for the deploy scripts that need no cloud account and no VM:
#   - syntax of every script (bash -n), and shellcheck when it is installed
#   - create.sh against a fake gcloud: a dry run touches nothing; a real run creates each resource once;
#     a second run creates nothing; every call targets the demo project and no other
#   - the firewall opens only 80, 443 and SSH; SSH is not open to the world unless asked for
#   - update.sh --dry-run packages exactly the files the service reads, and nothing from bench/ or data/
#   - ops.sh and provision.sh --dry-run run to the end without a login
# The release logic on the VM side (swap, health check, rollback) is tested by test-release.sh.
#
#   deploy/gcp/tests/run-tests.sh

set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GCP="$(cd "$HERE/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

pass=0 fail=0
check() {  # check <description> <command...>
  local what="$1"; shift
  if "$@" >/dev/null 2>&1; then pass=$((pass + 1)); printf '  ok    %s\n' "$what"; else fail=$((fail + 1)); printf '  FAIL  %s\n' "$what"; fi
}
has() { grep -qE -- "$1" "$2"; }
lacks() { ! grep -qE -- "$1" "$2"; }

echo "== syntax"
for f in "$GCP"/*.sh "$GCP"/vm/*.sh "$GCP"/vm/edgewise-healthcheck "$HERE"/*.sh "$HERE/fake-gcloud"; do
  check "bash -n $(basename "$f")" bash -n "$f"
done
if command -v shellcheck >/dev/null 2>&1; then
  check "shellcheck" shellcheck -x --shell=bash "$GCP"/*.sh "$GCP"/vm/*.sh "$GCP"/vm/edgewise-healthcheck "$HERE"/*.sh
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
check "plan: VM disk is SSD" has "boot-disk-type pd-ssd" "$out"
check "plan: never sets a default project" lacks "set-as-default" "$out"

echo "== create.sh against the fake gcloud"
rm -rf "$FAKE_STATE"
BILLING_ACCOUNT=AAAA-BBBB-CCCC "$GCP/create.sh" --yes >"$WORK/run1.out" 2>&1 || { cat "$WORK/run1.out"; }
check "first run succeeds" has "The cloud side is ready" "$WORK/run1.out"
for r in "projects:edgewise-demo" "compute_instances:edgewise" "compute_addresses:edgewise-ip" "compute_networks:edgewise-net" \
  "compute_firewall-rules:edgewise-allow-web" "compute_firewall-rules:edgewise-allow-ssh" "secrets:edgewise-api-key" \
  "iam_service-accounts:edgewise-vm"; do
  check "created $r" test -f "$FAKE_STATE/res-$r"
done
check "budget created" test -f "$FAKE_STATE/budget"
check "billing linked" test -f "$FAKE_STATE/billing-edgewise-demo"
check "every call targeted edgewise-demo" lacks "^project=(UNSET|(gen-lang|[^e]))" "$FAKE_STATE/calls.log"
check "no call named another project" lacks "gen-lang-client" "$FAKE_STATE/calls.log"

: >"$FAKE_STATE/calls.log"
BILLING_ACCOUNT=AAAA-BBBB-CCCC "$GCP/create.sh" --yes >"$WORK/run2.out" 2>&1 || true
check "second run succeeds" has "The cloud side is ready" "$WORK/run2.out"
check "second run creates nothing" lacks " create " "$FAKE_STATE/calls.log"
check "second run says skip for the VM" has "skip +VM edgewise exists" "$WORK/run2.out"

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
check "no secret value ever appears in a gcloud call" bash -c "! grep -E 'sk-ant|api[_-]?key=' '$FAKE_STATE/calls.log'"

echo "== ops.sh and provision.sh --dry-run"
check "ops stop --dry-run" "$GCP/ops.sh" stop --dry-run
check "ops teardown --dry-run" "$GCP/ops.sh" teardown --dry-run
check "ops secret --dry-run" "$GCP/ops.sh" secret --dry-run
check "provision --dry-run" "$GCP/provision.sh" --dry-run

echo "== nothing secret in the tree"
check "no key-shaped strings in deploy/gcp" bash -c "! grep -rEI 'sk-ant-[A-Za-z0-9_-]{10,}|AIza[0-9A-Za-z_-]{20,}|BEGIN (RSA |EC )?PRIVATE KEY' '$GCP' --include='*' -l"

echo
printf '%d passed, %d failed\n' "$pass" "$fail"
[[ "$fail" == 0 ]]
