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
# On the fresh test set (bench/relate-repo/PREREGISTRATION-2.md), X runs counted only when that file,
# approved, declares arm X: the same fresh file as P, E and R, drawn from the freeze commit's seed, in
# X's own set beside theirs.
#
#   bench/relate-repo/run-relate-bench-x.sh STAGE [--arms X|X,R] [--jobs N] [--yes] [--date YYYY-MM-DD]
#                                                 [--env-file PATH]
#
# Stages: preflight, export, dry, smoke, dev, test, score, all; and on the fresh test set, fresh-dry,
# fresh-run and fresh-score. Read bench/relate-repo/RUNNING-X.md.
# The stages that spend money (smoke, dev, test, fresh-run) print an estimate and stop until you pass --yes.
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

The fresh test set (bench/relate-repo/PREREGISTRATION-2.md), arm X alone; these print counts, never a
question, and never draw: the draw is run-relate-bench.sh fresh-draw's, for every arm:
  fresh-dry    no model: arm X (with --arms X,R, R too) on the fresh file if it exists, else on a
               throwaway draw with the same exclusions, in a scratch folder outside the repo; the fence
               check, then score, check, report, the table by class and X's transcripts; prints pass or
               fail per step and counts only, and removes the scratch folder
  fresh-run    paid: the fresh file, counted, arm X, 1 run, into bench/results/relate-repo-fresh-x-<date>/;
               only when the approved pre-registration declares arm X, and the fresh run's own preflight
               passes (the draw, the frozen code, the clean tree)
  fresh-score  score-v2, check-v2, report-v2, the headline table, the cost and the table by class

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
case "$STAGE" in
  preflight|export|dry|smoke|dev|test|score|all) ;;
  fresh-dry|fresh-run|fresh-score) ;;
  *) usage >&2; die "unknown stage: $STAGE" ;;
esac
case "$ARMS" in X|x) ARMS="X"; TAG="x" ;; X,R|x,r) ARMS="X,R"; TAG="xr" ;; *) die "--arms takes X or X,R" ;; esac
# R's counted run on the fresh file is run-relate-bench.sh's, with P and E: X's counted set holds X alone.
case "$STAGE" in
  fresh-run|fresh-score)
    [ "$ARMS" = X ] || die "this script's fresh set is arm X alone: R runs in run-relate-bench.sh fresh-run" ;;
esac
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
FRESH="${RELATE_BENCH_FRESH:-bench/relate-repo/questions-fresh.toml}"
FRESH_PREREG="${RELATE_BENCH_FRESH_PREREG:-bench/relate-repo/PREREGISTRATION-2.md}"
# Beside run-relate-bench.sh's relate-repo-fresh-<date> (P, E and R), never in it.
FRESH_SET="relate-repo-fresh-x-$DATE"

case "$SCRATCH/" in "$REPO/"*) die "RELATE_BENCH_SCRATCH $SCRATCH is inside the repository; pick a folder outside it" ;; esac

WORLD_ARGS=()
[ -z "${RELATE_BENCH_STORE:-}" ] || WORLD_ARGS+=(--store "$RELATE_BENCH_STORE")
[ -z "${RELATE_BENCH_MANIFEST:-}" ] || WORLD_ARGS+=(--world-manifest "$RELATE_BENCH_MANIFEST")
RUN_ARGS=(${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"})
[ -z "${RELATE_BENCH_TOOLS:-}" ] || RUN_ARGS+=(--relate-tools "$RELATE_BENCH_TOOLS")
EXPORT_ARGS=(--role "$ROLE" --out "$REGION")
[ -z "${RELATE_BENCH_STORE:-}" ] || EXPORT_ARGS+=(--store "$RELATE_BENCH_STORE")
[ -z "${RELATE_BENCH_MANIFEST:-}" ] || EXPORT_ARGS+=(--world-manifest "$RELATE_BENCH_MANIFEST")
STORE_ARGS=()
[ -z "${RELATE_BENCH_STORE:-}" ] || STORE_ARGS+=(--store "$RELATE_BENCH_STORE")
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
# every Edgewise tool (about 15 minutes) runs too when RELATE_BENCH_FENCE_SWEEP=1.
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

# The fresh test set ---------------------------------------------------------------------------------------
#
# The file, its seed and its exclusions are run-relate-bench.sh's (PREREGISTRATION-2): this script never
# draws the fresh file, and prints counts, never a question. X's counted set sits beside the one of P, E
# and R, so a problem with X's file can never hold up theirs.

need_fresh_code() {
  [ -f src/edgewise/bench/qgen_relate_fresh.py ] && [ -f bench/relate-repo/run-relate-bench.sh ] \
    || die "the fresh stages need the fresh test set's code (bench/relate-repo/PREREGISTRATION-2.md) in this checkout"
}

# The approved pre-registration declares arm X: its status line starts **Status: APPROVED, its arms
# (Section 5) list X, and the command that runs X stands on a line of its own, as its runs show it. A
# sentence that only mentions the command is no declaration. Preflight checks the rest: committed as it
# stands, the fresh file's SHA-256 recorded.
need_fresh_declared() {
  local why="X's run on the fresh file is counted only when it is pre-registered."
  [ -f "$FRESH_PREREG" ] || die "No pre-registration at $FRESH_PREREG"
  grep -Eq '^\*\*Status: APPROVED([^A-Za-z]|$)' "$FRESH_PREREG" || die \
    "$FRESH_PREREG is not approved: no status line starts **Status: APPROVED. $why"
  awk '/^## 5\./ { on = 1; next } /^## / { on = 0 } on && /^- \*\*X\*\*/ { found = 1 } END { exit !found }' \
    "$FRESH_PREREG" || die "$FRESH_PREREG does not declare arm X: its Section 5 lists no '- **X**' arm. $why"
  grep -Eq '^bench/relate-repo/run-relate-bench-x\.sh fresh-run( |$)' "$FRESH_PREREG" || die \
    "$FRESH_PREREG does not declare arm X: no line of its own runs bench/relate-repo/run-relate-bench-x.sh" \
    "fresh-run. $why"
}

# The files whose anchors a fresh draw leaves out, read from run-relate-bench.sh's FRESH_EXCLUDE, so the two
# scripts never disagree. Only fresh-dry's throwaway draw, before the fresh file exists, uses them.
fresh_exclude_args() {
  local f
  EXCLUDE_ARGS=()
  while IFS= read -r f; do
    EXCLUDE_ARGS+=(--exclude "$f")
  done < <(sed -n '/^FRESH_EXCLUDE=(/,/^)/{/^ *bench\//{s/^ *//;s/ *$//;p}}' bench/relate-repo/run-relate-bench.sh)
  [ "${#EXCLUDE_ARGS[@]}" -gt 0 ] || die "no FRESH_EXCLUDE list in bench/relate-repo/run-relate-bench.sh"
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

# One step of fresh-dry, in a subshell: its output goes to a log in the scratch folder, and only pass or
# FAIL is printed. A step's commands stop it themselves (|| return 1): set -e does not hold in a condition.
fresh_step() { # name command...
  local name="$1" log
  shift
  FRESH_STEPS=$((FRESH_STEPS + 1))
  log="$FRESH_SCRATCH/logs/$FRESH_STEPS.log"
  if ("$@") >"$log" 2>&1; then
    printf '  pass  %s\n' "$name"
  else
    printf '  FAIL  %s\n' "$name"
    FRESH_FAILED=$((FRESH_FAILED + 1))
  fi
}

fresh_export() {
  if [ -f "$REGION" ]; then
    bench region-export "${EXPORT_ARGS[@]}" --check || return 1
  else
    bench region-export "${EXPORT_ARGS[@]}" || return 1
  fi
  fence_check
}

fresh_preflight_dry() { # questions
  bench relate-preflight --for dry --dev "$DEV" --test "$1" --no-estimate --region-export "$REGION" \
    ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"} ${RELATE_BENCH_TOOLS:+--relate-tools "$RELATE_BENCH_TOOLS"}
}

stage_fresh_dry() {
  need_fresh_code
  FRESH_SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/relate-fresh-x-dry.XXXXXX")"
  trap fresh_cleanup EXIT
  case "$FRESH_SCRATCH/" in "$REPO"/*) die "the scratch folder $FRESH_SCRATCH is inside the repository" ;; esac
  mkdir -p "$FRESH_SCRATCH/logs" "$FRESH_SCRATCH/sets"
  FRESH_STEPS=0
  FRESH_FAILED=0
  local file set="relate-repo-fresh-$TAG-dry-$DATE" seed s q n ids
  heading "fresh dry run of arms $ARMS (no model is called; output kept in a scratch folder, then removed)"
  if [ -f "$FRESH" ]; then
    file="$FRESH"
    echo "  questions: $FRESH (the fresh draw, the file of P, E and R)"
    fresh_step "the file is the draw its header describes (its seed from the freeze commit)" \
      bench questions-relate --verify "$FRESH" ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
  else
    fresh_exclude_args
    file="$FRESH_SCRATCH/questions-fresh-throwaway.toml"
    seed="$("$PY" -c 'import secrets; print("throwaway " + secrets.token_hex(16))')"
    echo "  questions: a throwaway draw with a random seed ($FRESH does not exist yet)"
    fresh_step "throwaway fresh draw, leaving out the anchors of $((${#EXCLUDE_ARGS[@]} / 2)) files" \
      bench questions-relate --set fresh --seed "$seed" "${EXCLUDE_ARGS[@]}" --out "$file" \
      ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
  fi
  if [ ! -f "$file" ]; then
    echo "fresh dry stage: FAIL (no question file)"
    exit 1
  fi
  local failed_before="$FRESH_FAILED"
  fresh_step "the region export, and its fence check (edgewise bench region-fence)" fresh_export
  if [ "$FRESH_FAILED" != "$failed_before" ]; then  # no server is started on a file that failed its proof
    echo "  skip  every step that serves the export"
    echo
    echo "fresh dry stage: FAIL (the region export or its fence check; RELATE_BENCH_KEEP_SCRATCH=1 keeps the logs)"
    exit 1
  fi
  fresh_step "preflight (dry), with the region export" fresh_preflight_dry "$file"
  fresh_step "run-v2 --dry-run, arms $ARMS, 1 run" \
    bench run-v2 --world relate-repo --role "$ROLE" --dry-run --set "$set" --out "$FRESH_SCRATCH/sets" \
      --questions "$file" --arms "$ARMS" --runs 1 --jobs "$JOBS" --edgewise-profile "$PROFILE" \
      --region-export "$REGION" ${RUN_ARGS[@]+"${RUN_ARGS[@]}"}
  s="$FRESH_SCRATCH/sets/$set"
  fresh_step "score-v2" bench score-v2 "$s"
  fresh_step "check-v2 (the second checker)" bench check-v2 "$s"
  fresh_step "report-v2" bench report-v2 "$s"
  fresh_step "relate-errors" bench relate-errors "$s"
  local errors_log="$FRESH_SCRATCH/logs/$FRESH_STEPS.log"
  fresh_step "relate-headline" bench relate-headline "$s"
  fresh_step "relate-cost" bench relate-cost "$s"
  fresh_step "relate-by-class" bench relate-by-class "$s"
  fresh_step "arm X's transcripts: only the region's ids, real tool calls" bench region-x-dry-check "$s"
  if ids="$(bench relate-ids "$file" --first 100000 2>/dev/null)"; then
    q="$(printf '%s\n' "$ids" | tr ',' '\n' | grep -c . || true) questions"
  else
    q="no question count (relate-ids failed)"
    FRESH_FAILED=$((FRESH_FAILED + 1))
  fi
  n="$(grep -oE '[0-9]+ conversations, [0-9]+ with an error' "$errors_log" || true)"
  echo "  counts: $q; ${n:-no conversation count}"
  echo
  if [ "$FRESH_FAILED" = 0 ]; then
    local kept="the scratch folder is removed"
    [ "${RELATE_BENCH_KEEP_SCRATCH:-}" != 1 ] || kept="the scratch folder is kept"
    echo "fresh dry stage: pass ($FRESH_STEPS steps; nothing was spent; $kept)"
  else
    echo "fresh dry stage: FAIL ($FRESH_FAILED of $FRESH_STEPS steps; RELATE_BENCH_KEEP_SCRATCH=1 keeps the logs)"
    exit 1
  fi
}

stage_fresh_run() {
  need_fresh_code
  need_fresh_declared
  heading "estimate for the fresh run (arm X, 1 run)"
  bench relate-estimate --test "$FRESH" --runs 1 --jobs "$JOBS" --arms X --stage fresh
  stage_export
  heading "preflight (fresh), with the region export"
  bench relate-preflight --for fresh --test "$FRESH" --prereg "$FRESH_PREREG" --runs 1 --jobs "$JOBS" \
    --no-estimate --region-export "$REGION" ${ENV_ARGS[@]+"${ENV_ARGS[@]}"} ${WORLD_ARGS[@]+"${WORLD_ARGS[@]}"} \
    ${RELATE_BENCH_TOOLS:+--relate-tools "$RELATE_BENCH_TOOLS"}
  confirm fresh-run
  heading "fresh set $FRESH_SET: $FRESH, arm X, 1 run, counted (beside relate-repo-fresh-$DATE)"
  run_x "$FRESH_SET" "$RESULTS" "$FRESH" --counted
  bench relate-errors "$RESULTS/$FRESH_SET" || die "the fresh set has conversation errors: see above; a resume does not retry them"
  echo "Fresh set written to $RESULTS/$FRESH_SET"
}

stage_fresh_score() {
  need_fresh_code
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
  fresh-dry) stage_fresh_dry ;;
  fresh-run) stage_fresh_run ;;
  fresh-score) stage_fresh_score ;;
esac
