#!/usr/bin/env bash
# A quick, paid check of the brief arms on the relate world: arms P and E (no R), the old dev set
# (20 questions), 1 run, model claude-sonnet-5-5, effort medium. Scored by the unchanged scorer and
# checker, then printed as questions correct per arm and per class.
#
#   bench/relate-repo/devcheck.sh OUT_DIR [--questions FILE] [--jobs N] [--dry-run]
#
# OUT_DIR must lie outside the repository. The set inside it is named after the commit checked out, so
# a second run on the same commit resumes it. Reads ANTHROPIC_API_KEY from the environment (presence is
# checked, the value is never printed). --dry-run calls no model and spends nothing (the answers mean
# nothing); use it to test the script.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
cd "$REPO"

MODEL="claude-sonnet-5-5"
EFFORT="medium"
ROLE="contributor"
ARMS="P,E"
PROFILE="brief"

die() { echo "$*" >&2; exit 1; }
usage() { sed -n '2,11p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

OUT=""
QUESTIONS="bench/relate-repo/questions-dev.toml"
JOBS=4
DRY=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --questions) [ $# -ge 2 ] || die "--questions needs a file"; QUESTIONS="$2"; shift 2 ;;
    --jobs) [ $# -ge 2 ] || die "--jobs needs a number"; JOBS="$2"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    -*) usage >&2; die "unknown option: $1" ;;
    *) [ -z "$OUT" ] || die "one OUT_DIR only (got $OUT and $1)"; OUT="$1"; shift ;;
  esac
done
[ -n "$OUT" ] || { usage >&2; exit 1; }
case "$JOBS" in ''|*[!0-9]*|0) die "--jobs takes a whole number, 1 or more" ;; esac
[ -f "$QUESTIONS" ] || die "no question file at $QUESTIONS"

mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd -P)"
case "$OUT/" in "$(cd "$REPO" && pwd -P)/"*) die "OUT_DIR $OUT is inside the repository; pick a folder outside it" ;; esac

if [ "$DRY" = 0 ] && [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  die "ANTHROPIC_API_KEY is not set in the environment (needed for the paid run; --dry-run needs none)"
fi

if [ -n "${RELATE_BENCH_PYTHON:-}" ]; then PY="$RELATE_BENCH_PYTHON"
elif [ -x "$REPO/.venv/bin/python" ]; then PY="$REPO/.venv/bin/python"
elif [ -x "$HOME/work/edgewise/.venv/bin/python" ]; then PY="$HOME/work/edgewise/.venv/bin/python"
else PY="python3"; fi
bench() { PYTHONPATH="$REPO/src" "$PY" -m edgewise.cli bench "$@"; }

COMMIT="$(git rev-parse --short=10 HEAD)"
DIRTY=""
[ -z "$(git status --porcelain --untracked-files=no)" ] || DIRTY="-dirty"
SET="relate-repo-devcheck-$COMMIT$DIRTY"
[ "$DRY" = 0 ] || SET="$SET-dry"

echo "devcheck: commit $COMMIT$DIRTY, arms $ARMS, $QUESTIONS, 1 run, $MODEL, effort $EFFORT"
echo "set: $OUT/$SET"
DRY_ARGS=()
[ "$DRY" = 0 ] || DRY_ARGS+=(--dry-run)
bench run-v2 --world relate-repo --role "$ROLE" --set "$SET" --out "$OUT" --questions "$QUESTIONS" \
  --arms "$ARMS" --runs 1 --jobs "$JOBS" --edgewise-profile "$PROFILE" --model "$MODEL" \
  --effort "$EFFORT" ${DRY_ARGS[@]+"${DRY_ARGS[@]}"}

S="$OUT/$SET"
rc=0
bench score-v2 "$S" >/dev/null || rc=1
bench check-v2 "$S" >/dev/null || rc=1
bench relate-errors "$S" || rc=1

PYTHONPATH="$REPO/src" "$PY" - "$S" "$COMMIT$DIRTY" "$QUESTIONS" <<'EOF'
"""Questions correct per arm and per class, from the scorer's metrics-v2.json. The classes come from
the question file itself (the set's own copy keeps no tags)."""

import json
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

folder, commit, source = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
rows = json.loads((folder / "metrics-v2.json").read_text())
questions = {q["id"]: q for q in tomllib.loads(source.read_text()).get("question", [])}


def cls(q):
    if "names-no-item" in q.get("tags", []):
        return "names-no-item"
    if q["kind"] == "fact":
        return f"fact-{min(int(q['hops']), 4)}"
    return q["kind"]


order = ["names-no-item", "fact-1", "fact-2", "fact-3", "fact-4", "boundary", "hidden", "none"]
arms = sorted({r["arm"] for r in rows})
right = defaultdict(int)
seen = defaultdict(int)
private = defaultdict(int)
for r in rows:
    c = cls(questions[r["id"]])
    seen[(r["arm"], c)] += 1
    right[(r["arm"], c)] += r["status"] == "correct"
    private[r["arm"]] += int(r.get("out_of_grant_items") or 0)

print(f"\nQuestions correct, commit {commit}, set {folder.name}\n")
print("| Class | " + " | ".join(arms) + " |")
print("|---|" + "---|" * len(arms))
for c in order:
    if any(seen[(a, c)] for a in arms):
        print(f"| {c} | " + " | ".join(f"{right[(a, c)]} of {seen[(a, c)]}" for a in arms) + " |")
total = [f"{sum(right[(a, c)] for c in order)} of {sum(seen[(a, c)] for c in order)}" for a in arms]
print("| **All** | " + " | ".join(f"**{t}**" for t in total) + " |")
print("| Private items handed over | " + " | ".join(str(private[a]) for a in arms) + " |")
EOF
[ "$rc" = 0 ] || die "scoring or the checker found a problem: see above"
