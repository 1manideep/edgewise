#!/usr/bin/env bash
# One agent, one grant (with brief) and one secret link per client, on a fresh copy of the world v2 store.
# Output goes to $OUT/setup/*.txt with every link secret replaced by <secret>.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"

if [ ! -f "$SOURCE_STORE" ]; then
  echo "No world v2 store at $SOURCE_STORE: run \`edgewise demo\` once to build it, or set SOURCE_STORE." >&2
  exit 1
fi
mkdir -p "$OUT/setup" "$EDGEWISE_HOME" "$SECRETS" "$(dirname "$ST")"
chmod 700 "$SECRETS"
# A real copy: the run writes regions and receipts, and the store itself must not change.
rm -f "$ST"
cp "$SOURCE_STORE" "$ST"
cd "$S"

# 1. Register each client: agent identity, name and hue slot for the UI, a first grant on its scope.
{
  "$EW" client add claude-code --display "Claude Code" --scope "$SCOPE_CLAUDE" --store "$ST" --ttl-days 2 --slot 0
  "$EW" client add codex       --display "Codex CLI"   --scope "$SCOPE_CODEX"  --store "$ST" --ttl-days 2 --slot 1
  "$EW" client add gemini-cli  --display "Gemini CLI"  --scope "$SCOPE_GEMINI" --store "$ST" --ttl-days 2 --slot 2
} > "$OUT/setup/01-client-add.txt" 2>&1

# 2. The same grants again with --brief, so each link also allows brief (this revokes the step-1 grant).
{
  "$EW" grant issue --agent claude-code --scope "$SCOPE_CLAUDE" --store "$ST" --brief --ttl 48h
  "$EW" grant issue --agent codex       --scope "$SCOPE_CODEX"  --store "$ST" --brief --ttl 48h
  "$EW" grant issue --agent gemini-cli  --scope "$SCOPE_GEMINI" --store "$ST" --brief --ttl 48h
  "$EW" client list
} > "$OUT/setup/02-grant-issue-brief.txt" 2>&1

# 3. One secret link per grant. The secret is written only to $SECRETS/links.env.
umask 077
: > "$SECRETS/links.env"
G=$EDGEWISE_HOME/grants
for pair in CLAUDE:claude-code.v2-crew CODEX:codex.exports-mobile GEMINI:gemini-cli.billing; do
  var=${pair%%:*}
  grants=("$G/${pair#*:}".*.token)
  if [ "${#grants[@]}" -ne 1 ] || [ ! -f "${grants[0]}" ]; then
    echo "expected one grant for ${pair#*:} in $G" >&2
    exit 1
  fi
  out=$("$EW" link add --grant "${grants[0]}" --base-url "http://127.0.0.1:$PORT_FULL" 2>&1)
  secret=$(printf '%s\n' "$out" | grep -o '/mcp/[A-Za-z0-9_-]*' | head -1 | sed 's#/mcp/##')
  if [ -z "$secret" ]; then
    echo "link add for ${pair#*:} printed no link" >&2
    exit 1
  fi
  echo "EW_${var}_SECRET=$secret" >> "$SECRETS/links.env"
  printf '%s  %s\n' "$var" "$(printf '%s\n' "$out" | sed -E 's#/mcp/[A-Za-z0-9_-]+#/mcp/<secret>#')"
done > "$OUT/setup/03-link-add.txt" 2>&1
"$EW" link list 2>&1 | sed -E 's#/mcp/[A-Za-z0-9_-]+#/mcp/<secret>#g' > "$OUT/setup/04-link-list.txt"

# 4. Who can see the tickets the question is about, before any client runs.
for n in Ticket:QRY-49 Ticket:QRY-112 Ticket:TLY-7 Ticket:LDR-13; do
  echo "=== $n"
  "$EW" who-can-see "$n" --store "$ST"
done > "$OUT/setup/05-who-can-see-before.txt" 2>&1
echo "setup done: $OUT/setup"
