#!/usr/bin/env bash
# The crew org chart example, end to end: import a CrewAI crew of three agents onto world v2, let each role work
# (scripted MCP calls through `edgewise serve`, no llm), then ask the three questions.
#
# It runs on a copy of data/demo-v2.rl in a scratch folder, with a home of its own: your store, your
# .edgewise folder and your audit log are not touched. Run it from the repo, with Edgewise installed (the
# main README's setup), after `edgewise demo` has built data/demo-v2.rl once.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
source_store="${STORE:-$repo/data/demo-v2.rl}"
python="${PYTHON:-python}"

if [ ! -f "$source_store" ]; then
  echo "There is no $source_store yet: run edgewise demo once (see the main README), then this again." >&2
  exit 1
fi
command -v edgewise >/dev/null || { echo "edgewise is not on PATH: activate the venv from the setup." >&2; exit 1; }

work="${WORK:-$(mktemp -d "${TMPDIR:-/tmp}/edgewise-crew.XXXXXX")}"
mkdir -p "$work"
cp "$source_store" "$work/demo-v2.rl"
export EDGEWISE_HOME="$work/home"
store="$work/demo-v2.rl"

step() { printf '\n\033[1m$ %s\033[0m\n' "$*"; }

step edgewise crew import examples/crew-org-chart --store "$store" --config none
edgewise crew import "$here" --store "$store" --config none

step python examples/crew-org-chart/walks.py   "# each role at work: scripted MCP calls, no llm"
"$python" "$here/walks.py"

# 1. Who can read X? A decision, then a whole project.
step edgewise crew who-can-read Decision:D-527
edgewise crew who-can-read Decision:D-527
step edgewise crew who-can-read LDR
edgewise crew who-can-read LDR

# 2. Is this call allowed? (exit 0: allowed, 1: refused, 2: the org chart disagrees with the gate)
step edgewise crew can chatgpt walk Decision:D-527
edgewise crew can chatgpt walk Decision:D-527 || true
step edgewise crew can gemini walk Project:HLP
edgewise crew can gemini walk Project:HLP || true
step edgewise crew can claude-code walk Ticket:LDR-13
edgewise crew can claude-code walk Ticket:LDR-13 || true

# 3. Granted against exercised
step edgewise crew drift
edgewise crew drift

# The org chart is a graph: any question about it is one Cypher statement on the ledger.
q="MATCH (boss:Role)-[:SUPERVISES*0..]->(r:Role)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'})
RETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role"
step edgewise ledger query "\"$q\""
edgewise ledger query "$q"

echo
echo "The scratch store, home and ledger are in $work (delete it when done)."
