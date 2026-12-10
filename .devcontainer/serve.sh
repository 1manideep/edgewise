#!/bin/bash
# Run on each attach (postAttachCommand in devcontainer.json): the public demo on port 7490, the two MCP
# links (/mcp/scoped and /mcp/open) and each link's view of the UI, as on the live site. It is
# `edgewise host`, the read-only link server, on its own copy of the store. `edgewise demo` keeps its
# owner's view on 127.0.0.1 and port 7470 for the terminal. The Codespace's forwarded name is the one
# public name the server answers to; any other Host gets 421.
set -euo pipefail
cd "$(dirname "$0")/.."
port="${EDGEWISE_HOST_PORT:-7490}"
if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
  echo "The Edgewise public demo is already serving on port $port."
  exit 0
fi
args=(--store .edgewise/codespace/demo-v2.rl --port "$port")
if [ -n "${CODESPACE_NAME:-}" ] && [ -n "${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-}" ]; then
  public="$CODESPACE_NAME-$port.$GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN"
  args+=(--allowed-host "$public")
  echo "The public demo: https://$public/ (also in the Ports tab)."
fi
echo "In a new terminal: edgewise compare \"which tickets is QRY-49 blocked by?\" (no model, no key),"
echo "or edgewise demo for your own view and both links on 127.0.0.1:7470."
exec .venv/bin/edgewise host "${args[@]}"
