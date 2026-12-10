#!/usr/bin/env bash
# Ask one client the two questions over its own Edgewise link, and keep the transcripts.
#   record.sh claude|gemini|codex [1|2]   (both questions unless one is named)
# Needs setup.sh and `serve.sh start` first. Each question writes $OUT/transcripts/<client>-q<n>.* with the
# link secret replaced by <secret>, and appends one line to $OUT/transcripts/timings.tsv.
# The client must be on PATH (claude, gemini, codex) and signed in; a client that is not is skipped.
# Gemini CLI reads GEMINI_API_KEY from the environment.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"
client=${1:-}
case "$client" in
  claude | gemini | codex) ;;
  *) echo "usage: record.sh claude|gemini|codex [1|2]" >&2; exit 2 ;;
esac
if ! command -v "$client" > /dev/null 2>&1; then
  echo "skip $client: no '$client' command on PATH"
  exit 0
fi
if [ "$client" = gemini ] && [ -z "${GEMINI_API_KEY:-}" ]; then
  echo "skip gemini: GEMINI_API_KEY is not set (the Gemini CLI settings here sign in with an API key)"
  exit 0
fi
var=EW_$(printf '%s' "$client" | tr '[:lower:]' '[:upper:]')_SECRET
if [ -z "${!var:-}" ]; then
  echo "No link for $client in $SECRETS/links.env: run setup.sh first." >&2
  exit 1
fi
umask 077   # the raw outputs below may hold the link secret until they are scrubbed
mkdir -p "$OUT/transcripts"

Q1="Using only the edgewise tools: which tickets is QRY-49 blocked by? Call brief first, then find to check. Reply with each blocking ticket's key and title, then one line naming the tools you called."
Q2="Using only the edgewise tools: what is ticket LDR-13 about, and what does it block? Its node id is Ticket:LDR-13: walk from it. If the tools refuse it or do not show it, say so plainly. End with one line naming the tools you called."

scrub() { sed -E "s#/mcp/[A-Za-z0-9_-]{20,}#/mcp/<secret>#g"; }
ports() { sed -e "s#127.0.0.1:7481/#127.0.0.1:$PORT_FULL/#" -e "s#127.0.0.1:7482/#127.0.0.1:$PORT_BRIEF/#"; }

# Each client runs in a folder of its own under the scratch folder, with its MCP config there.
mkdir -p "$S/run/claude" "$S/run/gemini/.gemini" "$S/run/codex"
ports < "$HERE/claude-mcp.json" > "$S/run/claude/mcp.json"
ports < "$HERE/gemini-settings.json" > "$S/run/gemini/.gemini/settings.json"

run_one() {  # $1 = question number, $2 = question
  local n=$1 q=$2 out=$OUT/transcripts/$client-q$1 t0 rc secs
  t0=$(date +%s)
  case $client in
    claude)
      cd "$S/run/claude"
      timeout 300 claude -p "$q" --model haiku \
        --mcp-config "$S/run/claude/mcp.json" --strict-mcp-config \
        --allowedTools "mcp__edgewise,mcp__edgewise-brief" --tools "" \
        --setting-sources project,local --no-session-persistence \
        --output-format stream-json --verbose < /dev/null > "$out.raw" 2> "$out.stderr.raw"
      rc=$? ;;
    gemini)
      cd "$S/run/gemini"   # .gemini/settings.json here holds the two links (gemini-settings.json)
      # (flags as name=value: a bare array flag before -p swallows words and reads as a second prompt)
      GEMINI_CLI_TRUST_WORKSPACE=true timeout 300 gemini -o stream-json \
        --allowed-mcp-server-names=edgewise --allowed-mcp-server-names=edgewise-brief --extensions=none \
        -p "$q" < /dev/null > "$out.raw" 2> "$out.stderr.raw"
      rc=$? ;;
    codex)
      cd "$S/run/codex"
      timeout 300 codex exec --strict-config --ephemeral --skip-git-repo-check \
        -s read-only -c 'approval_policy="never"' \
        -c "mcp_servers.edgewise.url=\"http://127.0.0.1:$PORT_FULL/mcp/$EW_CODEX_SECRET\"" \
        -c 'mcp_servers.edgewise.default_tools_approval_mode="approve"' \
        -c "mcp_servers.edgewise-brief.url=\"http://127.0.0.1:$PORT_BRIEF/mcp/$EW_CODEX_SECRET\"" \
        -c 'mcp_servers.edgewise-brief.default_tools_approval_mode="approve"' \
        --json -o "$out.last.raw" "$q" < /dev/null > "$out.raw" 2> "$out.stderr.raw"
      rc=$?
      if [ -f "$out.last.raw" ]; then scrub < "$out.last.raw" > "$out.last.txt"; rm -f "$out.last.raw"; fi ;;
  esac
  secs=$(( $(date +%s) - t0 ))
  scrub < "$out.raw" > "$out.jsonl"
  scrub < "$out.stderr.raw" > "$out.stderr.txt"
  rm -f "$out.raw" "$out.stderr.raw"
  printf "%s\t%s\tq%s\texit=%s\t%ss\n" "$(date -u +%FT%TZ)" "$client" "$n" "$rc" "$secs" >> "$OUT/transcripts/timings.tsv"
  echo "$client q$n exit=$rc ${secs}s -> $out.jsonl"
}

if [ -z "${2:-}" ] || [ "$2" = 1 ]; then run_one 1 "$Q1"; fi
if [ -z "${2:-}" ] || [ "$2" = 2 ]; then run_one 2 "$Q2"; fi
