# Paths and settings for the three-clients run. Source it from the other scripts; it holds no secret.
#
#   THREE_CLIENTS_DIR  scratch folder for the run (default: $TMPDIR/edgewise-three-clients). It holds a copy
#                      of the store, a fresh Edgewise home, the link secrets and the outputs. It must be
#                      outside the repository, so a run never changes `git status`.
#   EDGEWISE_BIN       the edgewise command (default: the repository's .venv, then edgewise on PATH).
#   SOURCE_STORE       the world v2 store to copy (default: data/demo-v2.rl, built by `edgewise demo`).
#   PORT_FULL, PORT_BRIEF  the two local servers (default 7481 and 7482).
#
# The link secrets are written only to $THREE_CLIENTS_DIR/secrets/links.env (folder 700, file 600) and are
# read into the environment from there. API keys are read from the environment only.

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
export ROOT

S=${THREE_CLIENTS_DIR:-${TMPDIR:-/tmp}/edgewise-three-clients}
mkdir -p -m 700 "$S"
S=$(cd "$S" && pwd)
case "$S/" in
  "$ROOT/"*) echo "THREE_CLIENTS_DIR ($S) is inside the repository; choose a folder outside it." >&2; exit 2 ;;
esac
# run-all.sh clears this folder's home, secrets and outputs, so it must be one the scripts made.
if [ -z "$(ls -A "$S")" ]; then : > "$S/.edgewise-three-clients"; fi
if [ ! -f "$S/.edgewise-three-clients" ]; then
  echo "$S is not empty and was not made by these scripts; set THREE_CLIENTS_DIR to a new folder." >&2
  exit 2
fi
export S
export OUT=$S/out                       # setup/, transcripts/, ledger/, logs/
export EDGEWISE_HOME=$S/home            # agent keys, grants, links, audit log
export ST=$S/store/demo-v2.rl           # a copy of $SOURCE_STORE, never the store itself
export SECRETS=$S/secrets
export SOURCE_STORE=${SOURCE_STORE:-$ROOT/data/demo-v2.rl}
export PORT_FULL=${PORT_FULL:-7481}     # find, walk, path, answer, why
export PORT_BRIEF=${PORT_BRIEF:-7482}   # brief, answer (--profile brief)

if [ -n "${EDGEWISE_BIN:-}" ]; then
  EW=$EDGEWISE_BIN
elif [ -x "$ROOT/.venv/bin/edgewise" ]; then
  EW=$ROOT/.venv/bin/edgewise
else
  EW=$(command -v edgewise || true)
fi
if [ -z "$EW" ]; then
  echo "edgewise not found: install it (docs/setup.md) or set EDGEWISE_BIN." >&2
  exit 2
fi
export EW

# The scope file of each client's grant, and the agent and display name it runs as.
export SCOPE_CLAUDE=$ROOT/bench/v2/scope-crew.toml      # region v2-crew
export SCOPE_CODEX=$ROOT/examples/three-clients/exports-mobile.toml  # region exports-mobile
export SCOPE_GEMINI=$ROOT/scopes/v2/billing.toml        # region billing

if [ -f "$SECRETS/links.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$SECRETS/links.env"
  set +a
fi
