#!/bin/bash
# Run once when the Codespace is created (onCreateCommand in devcontainer.json). It installs Edgewise into
# .venv, then runs `edgewise demo` until it serves and stops it. That first run fetches the embedding model
# (checked against its pinned sha256), builds world v2 at data/demo-v2.rl (checked against the graph digest
# the repository records) and issues the demo's two links, so in the terminal `edgewise demo` and
# `edgewise compare` start at once. The public demo (serve.sh) gets its own copy of the store.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check -e .

port=$(.venv/bin/python -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
.venv/bin/edgewise demo --no-open --port "$port" &
demo=$!
up() { .venv/bin/python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$port/', timeout=2)" 2>/dev/null; }
for _ in $(seq 1 900); do
  up && break
  if ! kill -0 "$demo" 2>/dev/null; then
    wait "$demo" || true
    echo "edgewise demo stopped before it served; see its lines above." >&2
    exit 1
  fi
  sleep 1
done
up || { echo "edgewise demo did not serve within 15 minutes." >&2; kill -INT "$demo"; exit 1; }
kill -INT "$demo"
wait "$demo" || true

mkdir -p .edgewise/codespace
cp data/demo-v2.rl .edgewise/codespace/demo-v2.rl
echo "Ready. In the terminal: edgewise demo, or edgewise compare \"which tickets is QRY-49 blocked by?\""
