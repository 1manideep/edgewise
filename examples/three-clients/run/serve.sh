#!/usr/bin/env bash
# Two local HTTP MCP servers on the same store copy and home, so every link answers on both:
#   :7481 the full profile (find, walk, path, answer, why), :7482 the brief profile (brief, answer).
# (Over HTTP, the full profile publishes brief only with --tiles, and one tile set fits one region, so
#  three regions take the brief profile on a second port instead.)
#   serve.sh start    serve.sh stop
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"
mkdir -p "$OUT/logs"

listening() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

case "${1:-}" in
  start)
    if [ ! -f "$ST" ]; then
      echo "No store copy at $ST: run setup.sh first." >&2
      exit 1
    fi
    for p in "$PORT_FULL" "$PORT_BRIEF"; do
      if listening "$p"; then
        echo "port $p is already in use: stop what holds it, or set PORT_FULL and PORT_BRIEF." >&2
        exit 1
      fi
    done
    cd "$S"
    nohup "$EW" serve --http --store "$ST" --port "$PORT_FULL" > "$OUT/logs/serve-full.log" 2>&1 &
    echo $! > "$S/serve-full.pid"
    nohup "$EW" serve --http --store "$ST" --port "$PORT_BRIEF" --profile brief \
      > "$OUT/logs/serve-brief.log" 2>&1 &
    echo $! > "$S/serve-brief.pid"
    rc=0
    for p in "$PORT_FULL" "$PORT_BRIEF"; do
      for _ in $(seq 60); do listening "$p" && break; sleep 1; done
      if listening "$p"; then echo "listening on $p"; else echo "NOT listening on $p (see $OUT/logs)"; rc=1; fi
    done
    exit $rc ;;
  stop)
    for f in serve-full serve-brief; do
      if [ -f "$S/$f.pid" ]; then
        kill "$(cat "$S/$f.pid")" 2>/dev/null && echo "stopped $f"
        rm -f "$S/$f.pid"
      fi
    done ;;
  *)
    echo "usage: serve.sh start|stop" >&2
    exit 2 ;;
esac
