#!/usr/bin/env bash
# Edgewise's own records of the run: the receipts mirrored into the ledger graph, per client.
#   ledger.sh [tag]    writes $OUT/ledger/<tag>-*.txt (tag defaults to "after")
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"
tag=${1:-after}
mkdir -p "$OUT/ledger"
cd "$S"
L=$OUT/ledger/$tag

"$EW" ledger sync --store "$ST" > "$L-0-sync.txt" 2>&1

# Every receipt line, by client, tool and outcome (ALLOW is the gate's yes, RESULT the walker's receipt).
"$EW" ledger query "MATCH (e:Entry) WHERE e.agent IS NOT NULL
  RETURN e.agent AS client, e.tool AS tool, e.decision AS decision, e.reason AS reason, count(*) AS receipts
  ORDER BY client, tool, decision, reason" > "$L-1-receipts-by-client.txt" 2>&1

# The refused calls, by client: what was asked for and why it was refused.
"$EW" ledger query "MATCH (w:Walk)-[:STEP]->(s:Step) WHERE s.error IS NOT NULL
  RETURN w.agent AS client, s.tool AS tool, s.error AS refused ORDER BY client" > "$L-2-refusals.txt" 2>&1

# What each client was shown, by project: no client should have a row for LDR.
"$EW" ledger query "MATCH (w:Walk)-[:STEP]->(:Step)-[:RETURNED]->(f:Ref)
  RETURN w.agent AS client, f.project AS project, f.label AS label, count(DISTINCT f) AS nodes
  ORDER BY client, project, label" > "$L-3-shown-by-client.txt" 2>&1

# Each client's walks: steps and the tools they called.
"$EW" ledger query "MATCH (w:Walk)-[:STEP]->(s:Step)
  RETURN w.agent AS client, w.grant AS grant, count(s) AS steps, collect(s.tool) AS tools
  ORDER BY client" > "$L-4-walks.txt" 2>&1

"$EW" ledger touched > "$L-5-touched.txt" 2>&1
"$EW" audit verify > "$L-6-audit-verify.txt" 2>&1

for n in Ticket:QRY-49 Ticket:QRY-112 Ticket:TLY-7 Ticket:LDR-13; do
  echo "=== $n"
  "$EW" who-can-see "$n" --store "$ST"
done > "$L-7-who-can-see.txt" 2>&1
for a in claude-code codex gemini-cli; do
  echo "=== $a"
  "$EW" why-not --agent "$a" Ticket:LDR-13 --store "$ST"
done > "$L-8-why-not-LDR-13.txt" 2>&1
echo "ledger written: $L-*.txt"
