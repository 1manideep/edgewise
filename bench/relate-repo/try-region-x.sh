#!/usr/bin/env bash
# Arm X's fence, end to end, with no model and no key. One role's grant on a copy of the relate world,
# that grant's region exported as its own .rl file, the proof that the file holds exactly the region,
# then the same Cypher through Relate's own MCP server on the whole store and on the export, side by side.
#
#   bench/relate-repo/try-region-x.sh [OUT_DIR] [--role ROLE] [--sweep]
#
#   1. edgewise grant issue              the role's grant (scopes/relate/ROLE.toml), on a copy of the store
#   2. edgewise export region            that grant's region, written to OUT_DIR/ROLE.rl
#   3. edgewise bench region-fence       the fence proof, each check reported apart; the leak sweep (every
#                                        tool, every seed, about 15 minutes) only with --sweep
#   4. edgewise bench region-x-compare   the same statements through `relate serve --mcp` on both files
#   5. how to serve the export to any MCP host
#
# ROLE is contributor (the default), maintainer, release-manager or security-reviewer. OUT_DIR (default:
# a new temporary folder) must lie outside the repository and is kept, with each step's full output in
# OUT_DIR/logs. The relate world store, data/relate-repo.rl, is only read: the grant is issued on a copy,
# and the store's SHA-256 is checked before and after. Calls no model and spends
# nothing. Exit 0 only when every step passes.
#
# On a fresh clone the script first makes what is missing, each with one line saying what it does and its
# output kept in OUT_DIR/logs, and stops with exit 1 if one fails:
#   - no Relate 1.5.0 CLI in .bench-tools: edgewise bench install-relate (Relate's own installer, checked
#     against its signed SHA256SUMS; once)
#   - no data/relate-repo.rl: edgewise world relate-fetch when the recorded graph is not in place (it
#     downloads the release asset and keeps it only if its SHA-256 is the manifest's), then edgewise
#     world relate (builds the store offline from it)
# A store or tools folder already in place is used as it is, with no request. Until the release asset is
# published, the fetch answers HTTP 404: with a copy of relate-repo-graph.json, run edgewise world
# relate-fetch --from <that file> and then this script again.
#
# Environment:
#   RELATE_BENCH_STORE        another store to read. It must exist: a store named here is never built, so
#                             a mistyped path does not start a build somewhere unexpected
#   RELATE_BENCH_TOOLS        another tools folder (installed into when it has no Relate)
#   RELATE_BENCH_GRAPH_URL    fetch the recorded graph from this address instead of the release (a mirror
#                             or a local server); the digest and size checks are the same
set -euo pipefail

CALLER="$(pwd -P)"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO="$(cd "$HERE/../.." && pwd -P)"
# A path given on the command line or in the environment is the caller's, not the repository's.
from_caller() { case "$1" in /*) printf '%s\n' "$1" ;; *) printf '%s\n' "$CALLER/$1" ;; esac; }
# resolved PATH: PATH with each folder that exists resolved (symbolic links, ..), the rest as written.
resolved() {
  local d="$1" rest=""
  while [ ! -d "$d" ]; do rest="/$(basename "$d")$rest"; d="$(dirname "$d")"; done
  printf '%s%s\n' "$(cd "$d" && pwd -P)" "$rest"
}
cd "$REPO"

STORE="data/relate-repo.rl"
[ -z "${RELATE_BENCH_STORE:-}" ] || STORE="$(from_caller "$RELATE_BENCH_STORE")"
MANIFEST="data/relate-repo/manifest.json"
TOOLS=".bench-tools"
[ -z "${RELATE_BENCH_TOOLS:-}" ] || TOOLS="$(from_caller "$RELATE_BENCH_TOOLS")"

die() { echo "$*" >&2; exit 1; }
usage() { sed -n '2,37p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

OUT=""
ROLE="contributor"
SWEEP=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --role) [ $# -ge 2 ] || die "--role needs a role"; ROLE="$2"; shift 2 ;;
    --sweep) SWEEP=1; shift ;;
    -*) usage >&2; die "unknown option: $1" ;;
    *) [ -z "$OUT" ] || die "one OUT_DIR only (got $OUT and $1)"; OUT="$1"; shift ;;
  esac
done
case "$ROLE" in
  contributor|maintainer|release-manager|security-reviewer) ;;
  *) die "--role is contributor, maintainer, release-manager or security-reviewer (got $ROLE)" ;;
esac
SCOPE="scopes/relate/$ROLE.toml"
[ -f "$SCOPE" ] || die "no scope file at $SCOPE"
if [ ! -f "$STORE" ] && [ -n "${RELATE_BENCH_STORE:-}" ]; then
  die "no store at $STORE (named by RELATE_BENCH_STORE). It is not built there: unset RELATE_BENCH_STORE to build data/relate-repo.rl, or build this one with: edgewise world relate --out $STORE"
fi
[ -f "$MANIFEST" ] || die "no world manifest at $MANIFEST"

if [ -n "${RELATE_BENCH_PYTHON:-}" ]; then PY="$RELATE_BENCH_PYTHON"
elif [ -x "$REPO/.venv/bin/python" ]; then PY="$REPO/.venv/bin/python"
elif [ -x "$HOME/work/edgewise/.venv/bin/python" ]; then PY="$HOME/work/edgewise/.venv/bin/python"
else PY="python3"; fi
ew() { PYTHONPATH="$REPO/src" "$PY" -m edgewise.cli "$@"; }

RELATE="$TOOLS/home/.local/bin/relate"

if [ -z "$OUT" ]; then
  OUT="$(mktemp -d "${TMPDIR:-/tmp}/edgewise-region-x.XXXXXX")"
fi
OUT="$(resolved "$(from_caller "$OUT")")"  # checked before anything is made
case "$OUT/" in "$REPO/"*) die "OUT_DIR $OUT is inside the repository; pick a folder outside it" ;; esac
if [ -e "$OUT" ]; then
  [ -d "$OUT" ] || die "OUT_DIR $OUT is a file; pick a new or empty folder"
  [ -z "$(ls -A "$OUT")" ] || die "OUT_DIR $OUT is not empty; pick a new or empty folder"
fi
mkdir -p "$OUT/logs"

# prepare TITLE LOG CMD...: one line saying what is done and why, then the command's output (shown as it
# comes and kept in OUT_DIR/logs/LOG). Not one of the numbered steps. A failure stops the run.
prepare() {
  local title="$1" log="$OUT/logs/$2"
  local t=$SECONDS
  shift 2
  echo
  echo "-- First run: $title"
  echo "   \$ edgewise $(printf '%q ' "${@:2}" | sed "s#$OUT/#OUT_DIR/#g; s/ \$//")"
  if "$@" 2>&1 | tee "$log" | sed 's/^/   /'; then
    echo "   (done in $((SECONDS - t)) s)"
  else
    echo "   FAILED. The full output is in $log" >&2
    if grep -q "HTTP 404" "$log"; then
      echo "   The recorded graph is a release asset, and it is not at that address yet. With a copy of relate-repo-graph.json: edgewise world relate-fetch --from <the copy>, then run this script again." >&2
    fi
    exit 1
  fi
}
if [ ! -x "$RELATE" ]; then
  prepare "installing Relate 1.5.0's CLI into $TOOLS, once (the fence proof and the comparison run it)" \
    install-relate.log ew bench install-relate --tools "$TOOLS"
  [ -x "$RELATE" ] || die "edgewise bench install-relate finished but there is still no Relate binary at $RELATE"
fi
if [ ! -f "$STORE" ]; then
  if [ ! -f .relate-snapshot/relate-repo-graph.json ] && [ ! -f .relate-snapshot/snapshot.json ]; then
    FETCH=(world relate-fetch)
    [ -z "${RELATE_BENCH_GRAPH_URL:-}" ] || FETCH+=(--url "$RELATE_BENCH_GRAPH_URL")
    prepare "downloading the recorded graph of Relate's repository (5 MB, kept only if its SHA-256 is the manifest's)" \
      relate-fetch.log ew "${FETCH[@]}"
  fi
  prepare "building the store $STORE offline from the recorded graph, once" \
    world-relate.log ew world relate --out "$STORE"
  [ -f "$STORE" ] || die "edgewise world relate finished but there is still no store at $STORE"
fi

sha() { "$PY" - "$1" <<'PY'
import hashlib, sys
h = hashlib.sha256()
with open(sys.argv[1], "rb") as f:
    for block in iter(lambda: f.read(1 << 20), b""):
        h.update(block)
print(h.hexdigest())
PY
}

START=$SECONDS
N=0
# The grant's token id is neither shown nor logged: nothing here needs it, and the grant itself is the file
# in OUT_DIR/home.
mask() { sed -E 's/^([[:space:]]*token[[:space:]]+)[0-9A-Za-z_-]{16,}[[:space:]]*$/\1(not shown)/'; }
# The shared store must be byte for byte as it was, whether the steps pass or fail.
store_unchanged() {
  local now
  now="$(sha "$STORE")"
  [ "$now" = "$BEFORE" ] || { echo "$STORE changed while this ran (sha256 $BEFORE before, $now after)" >&2; return 1; }
}
# step TITLE LOG CMD...: run it, show its output, keep it in OUT_DIR/logs/LOG, stop at the first failure.
step() {
  local title="$1" log="$OUT/logs/$2" t=$SECONDS
  shift 2
  N=$((N + 1))
  echo
  echo "== $N. $title"
  echo "   \$ edgewise $(printf '%q ' "${@:2}" | sed "s#$OUT/#OUT_DIR/#g; s/ \$//")"
  if "$@" 2>&1 | mask >"$log"; then
    sed 's/^/   /' "$log"
    echo "   (passed in $((SECONDS - t)) s)"
  else
    local code=$?
    sed 's/^/   /' "$log"
    echo "   FAILED (exit $code). The full output is in $log" >&2
    store_unchanged || true
    exit 1
  fi
}

echo "Arm X's fence for the $ROLE role, with no model and no key."
echo "OUT_DIR is $OUT"
BEFORE="$(sha "$STORE")"
cp --reflink=auto "$STORE" "$OUT/store.rl" 2>/dev/null || cp "$STORE" "$OUT/store.rl"
[ "$(sha "$OUT/store.rl")" = "$BEFORE" ] || die "the copy of $STORE does not match it"
export EDGEWISE_HOME="$OUT/home"

step "The $ROLE role's grant, on a copy of the store (OUT_DIR/store.rl), in a fresh home (OUT_DIR/home)" \
  grant.log ew grant issue --agent "$ROLE-bot" --scope "$SCOPE" --store "$OUT/store.rl" --ttl 1h
step "That grant's region, as its own file" \
  export.log ew export region --grant "$ROLE-bot" --store "$OUT/store.rl" "$OUT/$ROLE.rl"
FENCE=(--store "$STORE" --scope "$SCOPE" --world relate-repo --json "$OUT/fence.json")
[ "$SWEEP" = 1 ] || FENCE+=(--no-sweep)
step "The fence proof: the file holds exactly the region and nothing outside it" \
  fence.log ew bench region-fence "$OUT/$ROLE.rl" "${FENCE[@]}" --relate-tools "$TOOLS"
step "The same Cypher through Relate's own MCP server, on the whole store and on the export" \
  compare.log ew bench region-x-compare "$OUT/$ROLE.rl" --role "$ROLE" --store "$STORE" \
  --world-manifest "$MANIFEST" --relate-tools "$TOOLS"

if [ "$(sha "$OUT/store.rl")" = "$BEFORE" ]; then
  echo
  echo "   The copy of the store is byte for byte the same after the grant and the export: neither wrote to it."
else
  echo
  echo "   Issuing the grant wrote to the copy of the store (it stored the region there). $STORE is not touched."
fi
SERVE="$(sed -n 's/^ *serve it: edgewise serve //p' "$OUT/logs/export.log")"
[ -n "$SERVE" ] || die "edgewise export region did not say how to serve the export"
store_unchanged || exit 1
cat <<EOF

== $((N + 1)). Serve it to any MCP host
   The export is an ordinary Relate file. Any MCP host can serve it with Relate's own server:

     relate serve --database $OUT/$ROLE.rl --mcp stdio --read-only --safe

   (this checkout's Relate 1.5.0 is $(cd "$(dirname "$RELATE")" && pwd -P)/relate). As an .mcp.json entry:

     {"mcpServers": {"edgewise-$ROLE": {"command": "relate", "args": ["serve", "--database",
       "$OUT/$ROLE.rl", "--mcp", "stdio", "--read-only", "--safe"]}}}

   The same grant also opens it through Edgewise's own tools, for the hour the grant lasts (--ttl 1h):

     EDGEWISE_HOME=$OUT/home edgewise serve $SERVE

   A static copy does not follow the shared graph. When the graph changes, export the region again.

All $N steps passed in $((SECONDS - START)) s. $STORE is byte for byte the same (sha256 ${BEFORE:0:16}...).
Everything is in $OUT (remove it when done).
EOF
