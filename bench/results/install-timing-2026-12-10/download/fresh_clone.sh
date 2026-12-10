#!/bin/bash
# fresh_clone.sh <repo> <release_dir> <logdir> [budget_seconds]
# PYV=3.12 (or any version uv can find or download) picks the Python; the default is the README's 3.13.
# For example, from the repository's root, with the release file in ~/release:
#   bash bench/results/install-timing-2026-12-10/download/fresh_clone.sh . ~/release /tmp/timing-run 40
# Clones <repo> (its HEAD) into a new folder, with a new empty HOME, serves <release_dir> on 127.0.0.1,
# and times the README's lines to the demo banner, phase by phase. Then Ctrl+C the demo and
# `git status --porcelain` in the clone. Writes <logdir>/{phases.txt,demo.log,status.txt,load.txt,python.txt}.
# Exit 0 when the banner came within the budget (default 40 s) and the clone's status is empty.
set -u
REPO=$(cd "$1" && pwd); REL=$(cd "$2" && pwd); LOG=$3; BUDGET=${4:-40}
mkdir -p "$LOG"; LOG=$(cd "$LOG" && pwd)
WORK=$(mktemp -d /tmp/h5clone.XXXXXX)
export HOME=$WORK/home; mkdir -p "$HOME"
UV=$(command -v uv) || { echo "uv is not on the PATH"; exit 1; }
export PATH=$(dirname "$UV"):/usr/local/bin:/usr/bin:/bin
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])'; }
now() { date +%s.%N; }
SRV_PID=""; DEMO_PID=""
cleanup() {
  [ -n "$DEMO_PID" ] && kill -INT "$DEMO_PID" 2>/dev/null; sleep 1; [ -n "$DEMO_PID" ] && kill "$DEMO_PID" 2>/dev/null
  [ -n "$SRV_PID" ] && kill "$SRV_PID" 2>/dev/null
  rm -rf "$WORK"
}
trap cleanup EXIT

{ echo "uptime before: $(uptime)"; } > "$LOG/load.txt"
SP=$(free_port); DP=$(free_port)
(cd "$REL" && exec python3 -m http.server "$SP" --bind 127.0.0.1 >"$WORK/http.log" 2>&1) & SRV_PID=$!

git clone -q "$REPO" "$WORK/edgewise" || { echo "clone failed"; exit 1; }
cd "$WORK/edgewise" || exit 1
: > "$LOG/phases.txt"
T0=$(now)
$UV venv --python "${PYV:-3.13}" -q >"$LOG/venv.log" 2>&1 || { cat "$LOG/venv.log"; exit 1; }
T1=$(now)
# shellcheck disable=SC1091
source .venv/bin/activate
python --version > "$LOG/python.txt" 2>&1
$UV pip install -q -e . >"$LOG/install.log" 2>&1 || { cat "$LOG/install.log"; exit 1; }
T2=$(now)

export EDGEWISE_DEMO_V2_URL="http://127.0.0.1:$SP/demo-v2-compact.rl"
FIFO=$WORK/demo.fifo; mkfifo "$FIFO"
# Each line the demo prints gets the seconds since T2 in front of it.
python3 -u -c '
import sys, time
t2 = float(sys.argv[1])
for line in sys.stdin:
    print(f"{time.time() - t2:7.2f}s  {line.rstrip()}", flush=True)
' "$T2" < "$FIFO" > "$LOG/demo.log" &
STAMP_PID=$!
edgewise demo --download --no-open --port "$DP" > "$FIFO" 2>&1 & DEMO_PID=$!

BANNER=""
for _ in $(seq 1 1200); do
  if grep -q "MCP, scoped" "$LOG/demo.log" 2>/dev/null; then BANNER=$(now); break; fi
  kill -0 "$DEMO_PID" 2>/dev/null || break
  sleep 0.1
done
T3=${BANNER:-$(now)}
kill -INT "$DEMO_PID" 2>/dev/null
for _ in $(seq 1 100); do kill -0 "$DEMO_PID" 2>/dev/null || break; sleep 0.1; done
kill -0 "$DEMO_PID" 2>/dev/null && kill "$DEMO_PID" 2>/dev/null
DEMO_PID=""
wait "$STAMP_PID" 2>/dev/null
git status --porcelain > "$LOG/status.txt"
echo "uptime after: $(uptime)" >> "$LOG/load.txt"

secs() { python3 -c "print(f'{float(\"$2\") - float(\"$1\"):.1f}')"; }
{
  echo "venv                 $(secs "$T0" "$T1") s   uv venv --python ${PYV:-3.13}"
  echo "install              $(secs "$T1" "$T2") s   uv pip install -e ."
  echo "demo to banner       $(secs "$T2" "$T3") s   edgewise demo --download (model, store, checks, seeding, regions)"
  echo "total to banner      $(secs "$T0" "$T3") s"
  echo "git status --porcelain: $( [ -s "$LOG/status.txt" ] && echo "NOT EMPTY" || echo "empty" )"
} | tee "$LOG/phases.txt"
cat "$LOG/load.txt"
[ -n "$BANNER" ] || { echo "no banner"; cat "$LOG/demo.log"; exit 1; }
[ ! -s "$LOG/status.txt" ] || { cat "$LOG/status.txt"; exit 1; }
python3 -c "import sys; sys.exit(0 if float('$(secs "$T0" "$T3")') <= $BUDGET else 1)" || { echo "over $BUDGET s"; exit 1; }
