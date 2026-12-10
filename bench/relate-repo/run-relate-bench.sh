#!/usr/bin/env bash
# The one command for the relate bench: Relate's own repository as a graph, role contributor, arms P, E
# and R, model claude-sonnet-5-5, effort medium.
#
#   bench/relate-repo/run-relate-bench.sh STAGE [--runs 1|3] [--jobs N] [--yes] [--date YYYY-MM-DD]
#                                               [--env-file PATH]
#
# Stages: preflight, dry, smoke, counted, dev, score, all. Read bench/relate-repo/RUNNING.md first.
# The stages that spend money (smoke, counted, dev) print an estimate and stop until you pass --yes.
# Every stage is safe to run again: run-v2 resumes a set from the conversations already on disk.
#
# Settings for tests and unusual machines, all optional:
#   RELATE_BENCH_PYTHON    the Python to use (default: ./.venv, then ~/work/edgewise/.venv, then python3)
#   RELATE_BENCH_DEV       the dev question file        (default bench/relate-repo/questions-dev.toml)
#   RELATE_BENCH_TEST      the test question file       (default bench/relate-repo/questions-test.toml)
#   RELATE_BENCH_PREREG    the pre-registration         (default bench/PREREGISTRATION-relate-repo.md)
#   RELATE_BENCH_SCRATCH   where dry and smoke sets go  (default /tmp/relate-bench-<date>)
#   RELATE_BENCH_RESULTS   where real sets go           (default bench/results)
#   RELATE_BENCH_STORE, RELATE_BENCH_MANIFEST, RELATE_BENCH_TOOLS   the store, its manifest, Relate's folder
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
cd "$REPO"

MODEL="claude-sonnet-5-5"
EFFORT="medium"
ROLE="contributor"
ARMS="P,E,R"
PROFILE="brief"

usage() {
  cat <<'EOF'
Usage: bench/relate-repo/run-relate-bench.sh STAGE [options]

Stages:
  preflight  check the environment, store, Relate 1.5.0, both question files, the pre-registration,
             the git tree and the API key (presence only); print the cost and time estimate
  dry        run every arm with no model on both question files, then score, check and report them
             (writes to a scratch folder outside the repo; spends nothing)
  smoke      paid and tiny: the first 2 dev questions, arms P, E and R, 1 run (scratch folder)
  counted    paid: the test file, counted, into bench/results/relate-repo-<date>/
  dev        paid: the dev file, not counted, into bench/results/relate-repo-dev-<date>/
  score      score-v2, check-v2, report-v2, then the headline table and the cost per 1,000 questions
  all        preflight, dry, smoke, counted, dev and score, in that order

Options:
  --runs 1|3         runs of every conversation (default 1)
  --jobs N           conversations in flight at once (default 4)
  --yes              start the stages that spend money (without it they print the estimate and stop)
  --date YYYY-MM-DD  the date in the set names (default today, UTC); pass the same date to resume
  --env-file PATH    a KEY=value file with ANTHROPIC_API_KEY
  -h, --help         this text
EOF
}

die() { echo "$*" >&2; exit 1; }

STAGE=""
RUNS=1
JOBS=4
YES=0
DATE="$(date -u +%F)"
ENV_FILE=""

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --runs) [ $# -ge 2 ] || die "--runs needs 1 or 3"; RUNS="$2"; shift 2 ;;
    --jobs) [ $# -ge 2 ] || die "--jobs needs a number"; JOBS="$2"; shift 2 ;;
    --yes) YES=1; shift ;;
    --date) [ $# -ge 2 ] || die "--date needs YYYY-MM-DD"; DATE="$2"; shift 2 ;;
    --env-file) [ $# -ge 2 ] || die "--env-file needs a path"; ENV_FILE="$2"; shift 2 ;;
    -*) usage >&2; die "unknown option: $1" ;;
    *) [ -z "$STAGE" ] || die "one stage at a time (got $STAGE and $1)"; STAGE="$1"; shift ;;
  esac
done

[ -n "$STAGE" ] || { usage >&2; exit 1; }
case "$STAGE" in preflight|dry|smoke|counted|dev|score|all) ;; *) usage >&2; die "unknown stage: $STAGE" ;; esac
case "$RUNS" in 1|3) ;; *) die "--runs takes 1 or 3" ;; esac
case "$JOBS" in ''|*[!0-9]*|0) die "--jobs takes a whole number, 1 or more" ;; esac
[[ "$DATE" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || die "--date takes YYYY-MM-DD"

if [ -n "${RELATE_BENCH_PYTHON:-}" ]; then PY="$RELATE_BENCH_PYTHON"
elif [ -x "$REPO/.venv/bin/python" ]; then PY="$REPO/.venv/bin/python"
elif [ -x "$HOME/work/edgewise/.venv/bin/python" ]; then PY="$HOME/work/edgewise/.venv/bin/python"
else PY="python3"; fi

DEV="${RELATE_BENCH_DEV:-bench/relate-repo/questions-dev.toml}"
TEST="${RELATE_BENCH_TEST:-bench/relate-repo/questions-test.toml}"
PREREG="${RELATE_BENCH_PREREG:-bench/PREREGISTRATION-relate-repo.md}"
SCRATCH="${RELATE_BENCH_SCRATCH:-/tmp/relate-bench-$DATE}"
RESULTS="${RELATE_BENCH_RESULTS:-bench/results}"
COUNTED_SET="relate-repo-$DATE"
DEV_SET="relate-repo-dev-$DATE"

WORLD_ARGS=()
[ -z "${RELATE_BENCH_STORE:-}" ] || WORLD_ARGS+=(--store "$RELATE_BENCH_STORE")
[ -z "${RELATE_BENCH_MANIFEST:-}" ] || WORLD_ARGS+=(--world-manifest "$RELATE_BENCH_MANIFEST")
[ -z "${RELATE_BENCH_TOOLS:-}" ] || WORLD_ARGS+=(--relate-tools "$RELATE_BENCH_TOOLS")
ENV_ARGS=()
[ -z "$ENV_FILE" ] || ENV_ARGS+=(--env-file "$ENV_FILE")

bench() { PYTHONPATH="$REPO/src" "$PY" -m edgewise.cli bench "$@"; }

heading() { printf '\n== %s ==\n' "$*"; }

preflight() { # level
  heading "preflight ($1)"
  bench relate-preflight --for "$1" --dev "$DEV" --test "$TEST" --prereg "$PREREG" \
    --runs "$RUNS" --jobs "$JOBS" ${ENV_ARGS[@]+"${ENV_ARGS[@]}"} ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"}
}

confirm() { # stage
  heading "estimate for $1"
  bench relate-estimate --dev "$DEV" --test "$TEST" --runs "$RUNS" --jobs "$JOBS" --stage "$1"
  if [ "$YES" != 1 ]; then
    echo
    echo "The $1 stage spends money on the API. Nothing has been spent." >&2
    echo "To start it, run the same command again with --yes." >&2
    exit 2
  fi
}

run_relate() { # set out questions runs [extra run-v2 args...]
  local set="$1" out="$2" questions="$3" runs="$4"
  shift 4
  local rc=0
  bench run-v2 --world relate-repo --role "$ROLE" --set "$set" --out "$out" \
    --questions "$questions" --arms "$ARMS" --runs "$runs" --jobs "$JOBS" \
    --edgewise-profile "$PROFILE" --model "$MODEL" --effort "$EFFORT" \
    ${ENV_ARGS[@]+"${ENV_ARGS[@]}"} ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"} "$@" || rc=$?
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

stage_preflight() { preflight all; }

stage_dry() {
  preflight dry
  local d="$SCRATCH/dry" rc=0 kind file
  rm -rf "$d"
  mkdir -p "$d"
  heading "dry run (no model is called; scratch folder $d)"
  for kind in test dev; do
    if [ "$kind" = test ]; then file="$TEST"; else file="$DEV"; fi
    bench run-v2 --world relate-repo --role "$ROLE" --dry-run --set "relate-repo-dry-$kind-$DATE" \
      --out "$d" --questions "$file" --arms "$ARMS" --runs 1 --jobs "$JOBS" \
      --edgewise-profile "$PROFILE" ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"}
  done
  for kind in test dev; do
    score_set "$d/relate-repo-dry-$kind-$DATE" || rc=1
  done
  [ "$rc" = 0 ] || die "the dry run found a problem: see above"
  echo
  echo "Dry stage passed. Nothing was spent. Scratch folder: $d"
}

stage_smoke() {
  preflight smoke
  confirm smoke
  local out="$SCRATCH/smoke" set="relate-repo-smoke-$DATE" ids
  ids="$(bench relate-ids "$DEV" --first 2)"
  heading "smoke: dev questions $ids, arms $ARMS, 1 run (scratch folder $out)"
  run_relate "$set" "$out" "$DEV" 1 --only "$ids"
  bench score-v2 "$out/$set"
  bench relate-errors "$out/$set" || die "the smoke run had a conversation error: stopping before the counted stage"
  echo "Smoke passed. Look at $out/$set/runs before the counted stage."
}

stage_counted() {
  preflight counted
  confirm counted
  heading "counted set $COUNTED_SET: $TEST, $RUNS run(s) per arm"
  run_relate "$COUNTED_SET" "$RESULTS" "$TEST" "$RUNS" --counted
  bench relate-errors "$RESULTS/$COUNTED_SET" || die "the counted set has conversation errors: see above; a resume does not retry them"
  echo "Counted set written to $RESULTS/$COUNTED_SET"
}

stage_dev() {
  preflight dev
  confirm dev
  heading "dev set $DEV_SET: $DEV, $RUNS run(s) per arm"
  run_relate "$DEV_SET" "$RESULTS" "$DEV" "$RUNS"
  bench relate-errors "$RESULTS/$DEV_SET" || die "the dev set has conversation errors: see above"
  echo "Dev set written to $RESULTS/$DEV_SET"
}

stage_score() {
  local rc=0 s found=0
  for s in "$RESULTS/$COUNTED_SET" "$RESULTS/$DEV_SET"; do
    if [ -f "$s/manifest.json" ]; then
      found=1
      score_set "$s" || rc=1
    else
      echo "No set at $s (run that stage first, with the same --date)."
    fi
  done
  [ "$found" = 1 ] || die "nothing to score"
  [ "$rc" = 0 ] || die "scoring found a problem: see above"
}

case "$STAGE" in
  preflight) stage_preflight ;;
  dry) stage_dry ;;
  smoke) stage_smoke ;;
  counted) stage_counted ;;
  dev) stage_dev ;;
  score) stage_score ;;
  all)
    stage_preflight
    stage_dry
    stage_smoke
    stage_counted
    stage_dev
    stage_score
    ;;
esac
