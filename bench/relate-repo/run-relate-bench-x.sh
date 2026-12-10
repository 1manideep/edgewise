#!/usr/bin/env bash
# The one command for arm X on the relate bench: Relate's MCP server on the agent's Edgewise region.
#
# Arm X is Relate 1.5.0's own MCP server, unmodified, with arm R's exact command and flags
# (relate serve --database FILE --mcp stdio --read-only --safe), R's prompt, model claude-sonnet-5-5,
# effort medium, R's tools and turn cap, scored by the same scorer. The one difference from R is the
# file: X serves the contributor's region, exported as its own .rl file by edgewise bench region-export.
# What is not in the region is not in the file.
#
# X WAS NOT IN THE APPROVED PRE-REGISTRATION (bench/PREREGISTRATION-relate-repo.md). Its run on the
# test file is a pilot: never --counted, written to its own folder, never mixed with the counted set.
#
#   bench/relate-repo/run-relate-bench-x.sh STAGE [--arms X|X,R] [--jobs N] [--yes] [--date YYYY-MM-DD]
#                                                 [--env-file PATH]
#
# Stages: preflight, export, dry, smoke, dev, test, score, all. Read bench/relate-repo/RUNNING-X.md.
# The stages that spend money (smoke, dev, test) print an estimate and stop until you pass --yes.
# Every stage is safe to run again: run-v2 resumes a set from the conversations already on disk, and
# refuses to resume one whose region export changed.
#
# Settings for tests and unusual machines, all optional:
#   RELATE_BENCH_PYTHON    the Python to use (default: ./.venv, then ~/work/edgewise/.venv, then python3)
#   RELATE_BENCH_DEV       the dev question file        (default bench/relate-repo/questions-dev.toml)
#   RELATE_BENCH_TEST      the test question file       (default bench/relate-repo/questions-test.toml)
#   RELATE_BENCH_SCRATCH   where dry and smoke sets go  (default /tmp/relate-bench-x-<date>)
#   RELATE_BENCH_RESULTS   where real sets go           (default bench/results)
#   RELATE_BENCH_REGION    the region export            (default .bench-regions/contributor.rl)
#   RELATE_BENCH_STORE, RELATE_BENCH_MANIFEST, RELATE_BENCH_TOOLS   the store, its manifest, Relate's folder
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
cd "$REPO"

MODEL="claude-sonnet-5-5"
EFFORT="medium"
ROLE="contributor"
ARMS="X"
PROFILE="brief"
RUNS=1

usage() {
  cat <<'EOF'
Usage: bench/relate-repo/run-relate-bench-x.sh STAGE [options]

Arm X: Relate's MCP server on the agent's Edgewise region. Not pre-registered: the test run is a pilot.

Stages:
  preflight  check the environment, store, Relate 1.5.0, both question files, the region export (when
             it exists) and the API key (presence only); print the cost and time estimate
  export     write the contributor's region export if it is missing (edgewise bench region-export),
             then check it as arm X checks it before it starts
  dry        arm X with no model on both question files, then score, check and report them, and check
             X's transcripts (writes to a scratch folder outside the repo; spends nothing)
  smoke      paid and tiny: the first 2 dev questions, 1 run (scratch folder)
  dev        paid: the dev file, 1 run, into bench/results/relate-repo-x-dev-<date>/
  test       paid: the test file, 1 run, a pilot (never counted), into bench/results/relate-repo-x-<date>/
  score      score-v2, check-v2, report-v2, then the headline table and the cost per 1,000 questions
  all        preflight, export, dry, smoke, dev, test and score, in that order

Options:
  --arms X|X,R       X alone (default), or X with R beside it as a same-day paired control
  --jobs N           conversations in flight at once (default 4)
  --yes              start the stages that spend money (without it they print the estimate and stop)
  --date YYYY-MM-DD  the date in the set names (default today, UTC); pass the same date to resume
  --env-file PATH    a KEY=value file with ANTHROPIC_API_KEY
  -h, --help         this text
EOF
}

die() { echo "$*" >&2; exit 1; }

STAGE=""
JOBS=4
YES=0
DATE="$(date -u +%F)"
ENV_FILE=""

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --arms) [ $# -ge 2 ] || die "--arms needs X or X,R"; ARMS="$2"; shift 2 ;;
    --jobs) [ $# -ge 2 ] || die "--jobs needs a number"; JOBS="$2"; shift 2 ;;
    --yes) YES=1; shift ;;
    --date) [ $# -ge 2 ] || die "--date needs YYYY-MM-DD"; DATE="$2"; shift 2 ;;
    --env-file) [ $# -ge 2 ] || die "--env-file needs a path"; ENV_FILE="$2"; shift 2 ;;
    -*) usage >&2; die "unknown option: $1" ;;
    *) [ -z "$STAGE" ] || die "one stage at a time (got $STAGE and $1)"; STAGE="$1"; shift ;;
  esac
done

[ -n "$STAGE" ] || { usage >&2; exit 1; }
case "$STAGE" in preflight|export|dry|smoke|dev|test|score|all) ;; *) usage >&2; die "unknown stage: $STAGE" ;; esac
case "$ARMS" in X|x) ARMS="X"; TAG="x" ;; X,R|x,r) ARMS="X,R"; TAG="xr" ;; *) die "--arms takes X or X,R" ;; esac
case "$JOBS" in ''|*[!0-9]*|0) die "--jobs takes a whole number, 1 or more" ;; esac
[[ "$DATE" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || die "--date takes YYYY-MM-DD"

if [ -n "${RELATE_BENCH_PYTHON:-}" ]; then PY="$RELATE_BENCH_PYTHON"
elif [ -x "$REPO/.venv/bin/python" ]; then PY="$REPO/.venv/bin/python"
elif [ -x "$HOME/work/edgewise/.venv/bin/python" ]; then PY="$HOME/work/edgewise/.venv/bin/python"
else PY="python3"; fi

DEV="${RELATE_BENCH_DEV:-bench/relate-repo/questions-dev.toml}"
TEST="${RELATE_BENCH_TEST:-bench/relate-repo/questions-test.toml}"
SCRATCH="${RELATE_BENCH_SCRATCH:-/tmp/relate-bench-x-$DATE}"
RESULTS="${RELATE_BENCH_RESULTS:-bench/results}"
REGION="${RELATE_BENCH_REGION:-.bench-regions/$ROLE.rl}"
# X alone: relate-repo-x-<date>; X with R beside it: relate-repo-xr-<date>, so the two never share a set.
TEST_SET="relate-repo-$TAG-$DATE"
DEV_SET="relate-repo-$TAG-dev-$DATE"

case "$SCRATCH/" in "$REPO/"*) die "RELATE_BENCH_SCRATCH $SCRATCH is inside the repository; pick a folder outside it" ;; esac

WORLD_ARGS=()
[ -z "${RELATE_BENCH_STORE:-}" ] || WORLD_ARGS+=(--store "$RELATE_BENCH_STORE")
[ -z "${RELATE_BENCH_MANIFEST:-}" ] || WORLD_ARGS+=(--world-manifest "$RELATE_BENCH_MANIFEST")
RUN_ARGS=(${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"})
[ -z "${RELATE_BENCH_TOOLS:-}" ] || RUN_ARGS+=(--relate-tools "$RELATE_BENCH_TOOLS")
EXPORT_ARGS=(--role "$ROLE" --out "$REGION")
[ -z "${RELATE_BENCH_STORE:-}" ] || EXPORT_ARGS+=(--store "$RELATE_BENCH_STORE")
[ -z "${RELATE_BENCH_MANIFEST:-}" ] || EXPORT_ARGS+=(--world-manifest "$RELATE_BENCH_MANIFEST")
ENV_ARGS=()
[ -z "$ENV_FILE" ] || ENV_ARGS+=(--env-file "$ENV_FILE")

bench() { PYTHONPATH="$REPO/src" "$PY" -m edgewise.cli bench "$@"; }

heading() { printf '\n== %s ==\n' "$*"; }

preflight() { # level
  heading "preflight ($1)"
  local region_args=()
  [ ! -f "$REGION" ] || region_args+=(--region-export "$REGION")
  [ -f "$REGION" ] || echo "  (no region export at $REGION yet: the export stage writes it)"
  bench relate-preflight --for "$1" --dev "$DEV" --test "$TEST" --no-estimate \
    ${region_args[@]+"${region_args[@]}"} ${ENV_ARGS[@]+"${ENV_ARGS[@]}"} ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"} \
    ${RELATE_BENCH_TOOLS:+--relate-tools "$RELATE_BENCH_TOOLS"}
}

estimate() { # stage
  bench relate-estimate --dev "$DEV" --test "$TEST" --runs "$RUNS" --jobs "$JOBS" --arms "$ARMS" --stage "$1"
}

show_estimate() { # stage: printed first, before any check, so it is seen even when a check fails
  heading "estimate for $1 (arms $ARMS)"
  estimate "$1"
}

confirm() { # stage
  if [ "$YES" != 1 ]; then
    echo
    echo "The $1 stage spends money on the API. Nothing has been spent." >&2
    echo "To start it, run the same command again with --yes." >&2
    exit 2
  fi
}

# The fence proof of the export (edgewise bench region-fence): its ids, every property value, its counts,
# its vectors, exactly the region by an independent walk, everything Relate's own server shows of it, and
# its raw bytes. A pass is kept in the scratch folder under the export's sha256, so a later stage on the
# same file, against the same shared store, does not redo it; a new export has a new sha256 and is checked
# again, and so is the same export against a store that changed. The leak sweep through
# every Edgewise tool (about 20 minutes) runs too when RELATE_BENCH_FENCE_SWEEP=1.
fence_check() {
  local sha stamp store="${RELATE_BENCH_STORE:-data/relate-repo.rl}" sweep=(--no-sweep)
  sha="$(sha256sum "$REGION" | cut -d' ' -f1)"
  stamp="$SCRATCH/region-fence-$sha.json"
  mkdir -p "$SCRATCH"
  [ "${RELATE_BENCH_FENCE_SWEEP:-0}" != 1 ] || sweep=()
  if [ -f "$stamp" ] && [ "${#sweep[@]}" = 1 ] && "$PY" - "$stamp" "$sha" "$store" <<'PYEOF'
import hashlib, json, sys
body = json.load(open(sys.argv[1], encoding="utf-8"))
prov = body.get("provenance", {})
with open(sys.argv[3], "rb") as f:
    store = hashlib.file_digest(f, "sha256").hexdigest()
fresh = prov.get("export_sha256_before") == prov.get("export_sha256_after") == sys.argv[2]
same_store = prov.get("store_sha256_before") == prov.get("store_sha256_after") == store
ok = body.get("format") == "edgewise-region-fence/1" and body.get("verdict") == "pass"
sys.exit(0 if ok and fresh and same_store else 1)
PYEOF
  then
    echo "fence check: passed before on this export (sha256 ${sha:0:12}, $stamp)"
    return 0
  fi
  heading "fence check of $REGION (edgewise bench region-fence)"
  rm -f "$stamp"
  bench region-fence "$REGION" --store "$store" \
    --scope "scopes/relate/$ROLE.toml" --world relate-repo \
    --manifest "${RELATE_BENCH_MANIFEST:-data/relate-repo/manifest.json}" \
    --relate-tools "${RELATE_BENCH_TOOLS:-.bench-tools}" "${sweep[@]}" --json "$stamp.part" \
    || { rm -f "$stamp.part"; die "the region export failed the fence check: see above"; }
  mv "$stamp.part" "$stamp"
}

stage_export() {
  heading "region export ($REGION)"
  if [ -f "$REGION" ]; then
    bench region-export "${EXPORT_ARGS[@]}" --check
  else
    bench region-export "${EXPORT_ARGS[@]}"
  fi
  fence_check
}

run_x() { # set out questions [extra run-v2 args...]
  local set="$1" out="$2" questions="$3"
  shift 3
  local rc=0
  bench run-v2 --world relate-repo --role "$ROLE" --set "$set" --out "$out" \
    --questions "$questions" --arms "$ARMS" --runs "$RUNS" --jobs "$JOBS" \
    --edgewise-profile "$PROFILE" --model "$MODEL" --effort "$EFFORT" --region-export "$REGION" \
    ${ENV_ARGS[@]+"${ENV_ARGS[@]}"} ${RUN_ARGS[@]+"${RUN_ARGS[@]}"} "$@" || rc=$?
  if [ "$rc" = 3 ]; then
    echo "Stopped: the API refused the account or stayed unavailable (the line above says which)." >&2
    echo "Nothing was recorded for the refused calls. Fix the account, then run the same command" >&2
    echo "with --date $DATE to resume the set $set." >&2
    exit 3
  fi
  [ "$rc" = 0 ] || exit "$rc"
}

# Score a set, run the independent checker, write the report and print the headline and the cost. One
# failing step does not hide the others; the exit status says if any failed.
score_set() { # folder
  local s="$1" rc=0
  heading "score $s"
  bench score-v2 "$s" || rc=1
  bench check-v2 "$s" || rc=1
  bench report-v2 "$s" || rc=1
  bench relate-errors "$s" || rc=1
  echo
  bench relate-headline "$s" | tee "$s/headline.md" || rc=1
  echo
  bench relate-cost "$s" | tee "$s/cost.md" || rc=1
  echo
  echo "Outputs in $s:"
  for f in manifest.json questions world.json runs metrics-v2.json check-v2.json disagreements-v2.json \
           region.json report.md hops.svg headline.md cost.md; do
    [ -e "$s/$f" ] && echo "  $s/$f"
  done
  return "$rc"
}

stage_preflight() {
  heading "estimate (arms $ARMS, 1 run; the test run is a pilot, never counted)"
  estimate all
  preflight test
}

stage_dry() {
  preflight dry
  stage_export
  local d="$SCRATCH/dry" rc=0 kind file
  rm -rf "$d"
  mkdir -p "$d"
  heading "dry run of arms $ARMS (no model is called; scratch folder $d)"
  for kind in test dev; do
    if [ "$kind" = test ]; then file="$TEST"; else file="$DEV"; fi
    bench run-v2 --world relate-repo --role "$ROLE" --dry-run --set "relate-repo-$TAG-dry-$kind-$DATE" \
      --out "$d" --questions "$file" --arms "$ARMS" --runs 1 --jobs "$JOBS" \
      --edgewise-profile "$PROFILE" --region-export "$REGION" ${RUN_ARGS[@]+"${RUN_ARGS[@]}"}
  done
  for kind in test dev; do
    score_set "$d/relate-repo-$TAG-dry-$kind-$DATE" || rc=1
    heading "arm X's transcripts ($kind)"
    bench region-x-dry-check "$d/relate-repo-$TAG-dry-$kind-$DATE" || rc=1
  done
  [ "$rc" = 0 ] || die "the dry run found a problem: see above"
  echo
  echo "Dry stage passed. Nothing was spent. Scratch folder: $d"
}

stage_smoke() {
  show_estimate smoke
  preflight smoke
  stage_export
  confirm smoke
  local out="$SCRATCH/smoke" set="relate-repo-$TAG-smoke-$DATE" ids
  ids="$(bench relate-ids "$DEV" --first 2)"
  heading "smoke: dev questions $ids, arms $ARMS, 1 run (scratch folder $out)"
  run_x "$set" "$out" "$DEV" --only "$ids"
  bench score-v2 "$out/$set"
  bench relate-errors "$out/$set" || die "the smoke run had a conversation error: stopping"
  echo "Smoke passed. Look at $out/$set/runs before the dev and test stages."
}

stage_dev() {
  show_estimate dev
  preflight dev
  stage_export
  confirm dev
  heading "dev set $DEV_SET: $DEV, arms $ARMS, 1 run (a pilot)"
  run_x "$DEV_SET" "$RESULTS" "$DEV"
  bench relate-errors "$RESULTS/$DEV_SET" || die "the dev set has conversation errors: see above"
  echo "Dev set written to $RESULTS/$DEV_SET"
}

stage_test() {
  show_estimate test
  preflight test
  stage_export
  confirm test
  heading "test set $TEST_SET: $TEST, arms $ARMS, 1 run (a pilot: X is not pre-registered, never counted)"
  run_x "$TEST_SET" "$RESULTS" "$TEST"
  bench relate-errors "$RESULTS/$TEST_SET" || die "the test set has conversation errors: see above"
  echo "Test pilot written to $RESULTS/$TEST_SET (not counted)"
}

stage_score() {
  local rc=0 s found=0
  for s in "$RESULTS/$TEST_SET" "$RESULTS/$DEV_SET"; do
    if [ -f "$s/manifest.json" ]; then
      found=1
      score_set "$s" || rc=1
    else
      echo "No set at $s (run that stage first, with the same --date and --arms)."
    fi
  done
  [ "$found" = 1 ] || die "nothing to score"
  [ "$rc" = 0 ] || die "scoring found a problem: see above"
}

case "$STAGE" in
  preflight) stage_preflight ;;
  export) stage_export ;;
  dry) stage_dry ;;
  smoke) stage_smoke ;;
  dev) stage_dev ;;
  test) stage_test ;;
  score) stage_score ;;
  all)
    stage_preflight
    stage_export
    stage_dry
    stage_smoke
    stage_dev
    stage_test
    stage_score
    ;;
esac
