#!/usr/bin/env bash
# The one command for the relate bench: Relate's own repository as a graph, role contributor, arms P, E
# and R, model claude-sonnet-5-5, effort medium.
#
#   bench/relate-repo/run-relate-bench.sh STAGE [--runs 1|3] [--jobs N] [--yes] [--date YYYY-MM-DD]
#                                               [--env-file PATH] [--commit REV]
#
# Stages: preflight, dry, smoke, counted, dev, score, all; and for the fresh test set (PREREGISTRATION-2):
# fresh-plan, fresh-draw, fresh-dry, fresh-run, fresh-score. Read bench/relate-repo/RUNNING.md first.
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
#   RELATE_BENCH_FRESH     the fresh test file          (default bench/relate-repo/questions-fresh.toml)
#   RELATE_BENCH_FRESH_PREREG  its pre-registration     (default bench/relate-repo/PREREGISTRATION-2.md)
#   RELATE_BENCH_KEEP_SCRATCH  1 keeps fresh-dry's scratch folder and logs (they hold its questions)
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

The fresh test set (bench/relate-repo/PREREGISTRATION-2.md); these print counts, never a question:
  fresh-plan   counts only: the anchors the excluded files leave per variant and class, and the mix a
               fresh draw would get; nothing is drawn
  fresh-draw   draw bench/relate-repo/questions-fresh.toml from --commit REV (the code freeze commit):
               the seed is the SHA-256 of its 40-character id; then verify it and print its SHA-256 line
  fresh-dry    no model: run every arm dry on the fresh file if it exists, else on a throwaway draw, in
               a scratch folder outside the repo, then score, check and tabulate it; prints pass or fail
               and counts only, and removes the scratch folder
  fresh-run    paid: the fresh file, counted, arms P, E and R, 1 run, into
               bench/results/relate-repo-fresh-<date>/
  fresh-score  score-v2, check-v2, report-v2, the headline table, the cost and the table by class

Options:
  --runs 1|3         runs of every conversation (default 1)
  --jobs N           conversations in flight at once (default 4)
  --yes              start the stages that spend money (without it they print the estimate and stop)
  --date YYYY-MM-DD  the date in the set names (default today, UTC); pass the same date to resume
  --env-file PATH    a KEY=value file with ANTHROPIC_API_KEY
  --commit REV       fresh-draw only: the code freeze commit (a full id, a tag or a branch)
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
COMMIT=""

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --runs) [ $# -ge 2 ] || die "--runs needs 1 or 3"; RUNS="$2"; shift 2 ;;
    --jobs) [ $# -ge 2 ] || die "--jobs needs a number"; JOBS="$2"; shift 2 ;;
    --yes) YES=1; shift ;;
    --date) [ $# -ge 2 ] || die "--date needs YYYY-MM-DD"; DATE="$2"; shift 2 ;;
    --env-file) [ $# -ge 2 ] || die "--env-file needs a path"; ENV_FILE="$2"; shift 2 ;;
    --commit) [ $# -ge 2 ] || die "--commit needs a commit"; COMMIT="$2"; shift 2 ;;
    -*) usage >&2; die "unknown option: $1" ;;
    *) [ -z "$STAGE" ] || die "one stage at a time (got $STAGE and $1)"; STAGE="$1"; shift ;;
  esac
done

[ -n "$STAGE" ] || { usage >&2; exit 1; }
case "$STAGE" in
  preflight|dry|smoke|counted|dev|score|all) ;;
  fresh-plan|fresh-draw|fresh-dry|fresh-run|fresh-score) ;;
  *) usage >&2; die "unknown stage: $STAGE" ;;
esac
[ -z "$COMMIT" ] || [ "$STAGE" = fresh-draw ] || die "--commit is for the fresh-draw stage"
case "$STAGE" in fresh-*) [ "$RUNS" = 1 ] || die "the fresh run is 1 run per arm (PREREGISTRATION-2)" ;; esac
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
FRESH="${RELATE_BENCH_FRESH:-bench/relate-repo/questions-fresh.toml}"
FRESH_PREREG="${RELATE_BENCH_FRESH_PREREG:-bench/relate-repo/PREREGISTRATION-2.md}"
FRESH_SET="relate-repo-fresh-$DATE"
# Every anchor a question of these files used is left out of the fresh draw (PREREGISTRATION-2).
FRESH_EXCLUDE=(
  bench/relate-repo/questions-test.toml
  bench/relate-repo/questions-dev.toml
  bench/relate-repo/extra-dev/questions-extra-dev-2.toml
  bench/relate-repo/extra-dev/questions-extra-dev-3.toml
  bench/relate-repo/extra-dev/questions-extra-dev-4.toml
)
EXCLUDE_ARGS=()
for f in "${FRESH_EXCLUDE[@]}"; do EXCLUDE_ARGS+=(--exclude "$f"); done

WORLD_ARGS=()
[ -z "${RELATE_BENCH_STORE:-}" ] || WORLD_ARGS+=(--store "$RELATE_BENCH_STORE")
[ -z "${RELATE_BENCH_MANIFEST:-}" ] || WORLD_ARGS+=(--world-manifest "$RELATE_BENCH_MANIFEST")
[ -z "${RELATE_BENCH_TOOLS:-}" ] || WORLD_ARGS+=(--relate-tools "$RELATE_BENCH_TOOLS")
STORE_ARGS=()
[ -z "${RELATE_BENCH_STORE:-}" ] || STORE_ARGS+=(--store "$RELATE_BENCH_STORE")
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

# The fresh test set ---------------------------------------------------------------------------------------

stage_fresh_plan() {
  heading "fresh plan: counts only, nothing drawn"
  bench questions-relate --plan-only "${EXCLUDE_ARGS[@]}" ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
}

stage_fresh_draw() {
  [ -n "$COMMIT" ] || die "fresh-draw needs --commit REV: the code freeze commit named in the report"
  [ ! -e "$FRESH" ] || die "$FRESH exists; a draw never overwrites it (fresh-dry checks it)"
  heading "fresh draw: the seed is the SHA-256 of commit $COMMIT"
  bench questions-relate --set fresh --seed-from-commit "$COMMIT" "${EXCLUDE_ARGS[@]}" --out "$FRESH" \
    ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
  bench questions-relate --verify "$FRESH" ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
  local sha commit
  sha="$("$PY" -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$FRESH")"
  commit="$(git -C "$REPO" rev-parse --verify --quiet "$COMMIT^{commit}" || true)"
  [ -n "$commit" ] || commit="$COMMIT"
  echo
  echo "Record these two lines in $FRESH_PREREG (section 3 and section 4), then commit both files before"
  echo "fresh-run; its preflight refuses a draw whose commit is not the recorded freeze commit:"
  echo "- **Freeze commit:** \`$commit\`"
  echo "- \`$FRESH\`: SHA-256 \`$sha\`"
}

FRESH_SCRATCH=""
fresh_cleanup() {
  if [ -z "$FRESH_SCRATCH" ] || [ ! -d "$FRESH_SCRATCH" ]; then return 0; fi
  if [ "${RELATE_BENCH_KEEP_SCRATCH:-}" = 1 ]; then
    echo "Kept $FRESH_SCRATCH (RELATE_BENCH_KEEP_SCRATCH=1). It holds questions: remove it when done." >&2
  else
    rm -rf "$FRESH_SCRATCH"
  fi
}

# One step of fresh-dry: its output goes to a log in the scratch folder, and only pass or FAIL is printed.
fresh_step() { # name command...
  local name="$1" log
  shift
  FRESH_STEPS=$((FRESH_STEPS + 1))
  log="$FRESH_SCRATCH/logs/$FRESH_STEPS.log"
  if "$@" >"$log" 2>&1; then
    printf '  pass  %s\n' "$name"
  else
    printf '  FAIL  %s\n' "$name"
    FRESH_FAILED=$((FRESH_FAILED + 1))
  fi
}

# The counts a log holds: a draw's summary and a set's conversation count. Never a question.
fresh_counts() { # log
  grep -E '^ +([0-9]+ questions of the [0-9]+ asked|class [a-z0-9-]+: asked|cell [a-z0-9, -]+: asked|class fills took:|no cell ran short)' "$1" \
    | sed -E 's/^ +/    /' || true
}

stage_fresh_dry() {
  FRESH_SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/relate-fresh-dry.XXXXXX")"
  trap fresh_cleanup EXIT
  case "$FRESH_SCRATCH/" in "$REPO"/*) die "the scratch folder $FRESH_SCRATCH is inside the repository" ;; esac
  mkdir -p "$FRESH_SCRATCH/logs" "$FRESH_SCRATCH/sets"
  FRESH_STEPS=0
  FRESH_FAILED=0
  local file set="relate-repo-fresh-dry-$DATE" seed
  heading "fresh dry run (no model is called; output kept in a scratch folder, then removed)"
  if [ -f "$FRESH" ]; then
    file="$FRESH"
    echo "  questions: $FRESH (the fresh draw)"
    fresh_step "the file is the draw its header describes" \
      bench questions-relate --verify "$FRESH" ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
    grep -E '^# ([0-9]+ questions of|class |cell |class fills|no cell)' "$FRESH" | sed -E 's/^# /    /' || true
  else
    file="$FRESH_SCRATCH/questions-fresh-throwaway.toml"
    seed="$("$PY" -c 'import secrets; print("throwaway " + secrets.token_hex(16))')"
    echo "  questions: a throwaway draw with a random seed ($FRESH does not exist yet)"
    fresh_step "throwaway fresh draw, with the five exclusions, checked against the oracle and the world" \
      bench questions-relate --set fresh --seed "$seed" "${EXCLUDE_ARGS[@]}" --out "$file" \
      ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
    fresh_counts "$FRESH_SCRATCH/logs/1.log"
  fi
  if [ ! -f "$file" ]; then
    echo "fresh dry stage: FAIL (no question file)"
    exit 1
  fi
  fresh_step "preflight (dry)" \
    bench relate-preflight --for dry --dev "$DEV" --test "$file" --no-estimate ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"}
  fresh_step "run-v2 --dry-run, arms $ARMS, 1 run" \
    bench run-v2 --world relate-repo --role "$ROLE" --dry-run --set "$set" --out "$FRESH_SCRATCH/sets" \
      --questions "$file" --arms "$ARMS" --runs 1 --jobs "$JOBS" --edgewise-profile "$PROFILE" \
      ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"}
  local s="$FRESH_SCRATCH/sets/$set"
  fresh_step "score-v2" bench score-v2 "$s"
  fresh_step "check-v2 (the second checker)" bench check-v2 "$s"
  fresh_step "report-v2" bench report-v2 "$s"
  fresh_step "relate-errors" bench relate-errors "$s"
  local errors_log="$FRESH_SCRATCH/logs/$FRESH_STEPS.log"
  fresh_step "relate-headline" bench relate-headline "$s"
  fresh_step "relate-cost" bench relate-cost "$s"
  fresh_step "relate-by-class" bench relate-by-class "$s"
  local q n
  q="$(bench relate-ids "$file" --first 100000 2>/dev/null | tr ',' '\n' | grep -c . || true)"
  n="$(grep -oE '[0-9]+ conversations, [0-9]+ with an error' "$errors_log" || true)"
  echo "  counts: $q questions; ${n:-no conversation count}"
  echo
  if [ "$FRESH_FAILED" = 0 ]; then
    echo "fresh dry stage: pass ($FRESH_STEPS steps; nothing was spent; the scratch folder is removed)"
  else
    echo "fresh dry stage: FAIL ($FRESH_FAILED of $FRESH_STEPS steps; RELATE_BENCH_KEEP_SCRATCH=1 keeps the logs)"
    exit 1
  fi
}

stage_fresh_run() {
  heading "preflight (fresh)"
  bench relate-preflight --for fresh --test "$FRESH" --prereg "$FRESH_PREREG" --runs 1 --jobs "$JOBS" \
    --no-estimate ${ENV_ARGS[@]+"${ENV_ARGS[@]}"} ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"}
  heading "estimate for the fresh run"
  bench relate-estimate --test "$FRESH" --runs 1 --jobs "$JOBS" --stage counted
  if [ "$YES" != 1 ]; then
    echo
    echo "The fresh-run stage spends money on the API. Nothing has been spent." >&2
    echo "To start it, run the same command again with --yes." >&2
    exit 2
  fi
  heading "fresh set $FRESH_SET: $FRESH, 1 run per arm"
  run_relate "$FRESH_SET" "$RESULTS" "$FRESH" 1 --counted
  bench relate-errors "$RESULTS/$FRESH_SET" || die "the fresh set has conversation errors: see above; a resume does not retry them"
  echo "Fresh set written to $RESULTS/$FRESH_SET"
}

stage_fresh_score() {
  local s="$RESULTS/$FRESH_SET" rc=0
  [ -f "$s/manifest.json" ] || die "No set at $s (run fresh-run first, with the same --date)."
  score_set "$s" || rc=1
  echo
  bench relate-by-class "$s" | tee "$s/by-class.md" || rc=1
  echo "  $s/by-class.md"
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
  fresh-plan) stage_fresh_plan ;;
  fresh-draw) stage_fresh_draw ;;
  fresh-dry) stage_fresh_dry ;;
  fresh-run) stage_fresh_run ;;
  fresh-score) stage_fresh_score ;;
esac
