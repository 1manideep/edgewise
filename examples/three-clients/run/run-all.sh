#!/usr/bin/env bash
# The whole recording in one go, on a fresh Edgewise home so the ledger holds only this run:
#   run-all.sh [claude] [gemini] [codex]      (all three when none is named)
# Fresh home -> grants and links -> both servers -> each client, both questions -> ledger -> servers stop.
# Everything is written under the scratch folder (env.sh), never into the repository.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"
[ $# -eq 0 ] && set -- claude gemini codex
"$HERE/serve.sh" stop > /dev/null 2>&1
rm -rf "$EDGEWISE_HOME" "$SECRETS" "$OUT"
"$HERE/setup.sh" || exit 1
"$HERE/serve.sh" start || { "$HERE/serve.sh" stop; exit 1; }
trap '"$HERE/serve.sh" stop' EXIT
for c in "$@"; do "$HERE/record.sh" "$c"; done
"$HERE/ledger.sh" after
echo "outputs: $OUT"
