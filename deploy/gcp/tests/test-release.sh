#!/usr/bin/env bash
# Runs vm/release.sh on this computer against the real service, to prove the swap, the health check and
# the rollback work. The service is started by a stand-in for systemctl that runs the EXACT ExecStart line
# of vm/edgewise.service.tmpl (same command, same environment, same arguments), with the unit's
# /opt/edgewise and /var/lib/edgewise paths moved under a scratch folder.
# The last part does the same for the compare runner: its unit's ExecStart, with the settings file
# vm/provision.sh writes, from the released tree alone, through a release that restarts and checks it.
# No Claude Code runs: stand-ins take the places of the claude and relate binaries and of the token.
# Then the live service: its unit's EXACT ExecStart against the released store (a copy), through a release
# that restarts it and waits for it to say ready, then the done-when question, its limits, and a search of
# its log and state folder for the question's text. These skip, saying so, while the release tree has no
# live service yet (python -m edgewise.runner live --help fails).
#
#   EDGEWISE_PYTHON=<python 3.13 with the dependencies installed> \
#   EDGEWISE_TEST_STORE=<a world v2 store, e.g. data/demo-v2.rl> \
#   deploy/gcp/tests/test-release.sh
#
# It reads the store, copies it into the scratch folder, and starts and stops the service several times.
# It installs nothing: the dependencies come from the interpreter you point it at. About 3 minutes,
# under 2 GB of memory, and it removes everything it made. RUNNER_TEST_PORT and LIVE_TEST_PORT move the
# runner's and the live service's ports.

set -Eeuo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GCP="$(cd "$HERE/.." && pwd)"
REPO="$(cd "$GCP/../.." && pwd)"
PY="${EDGEWISE_PYTHON:?set EDGEWISE_PYTHON to a python with the dependencies (the bin/python of a virtualenv)}"
STORE_SRC="${EDGEWISE_TEST_STORE:?set EDGEWISE_TEST_STORE to a world v2 store}"
VENV="$(cd "$(dirname "$PY")/.." && pwd)"
MODEL_CACHE="${EDGEWISE_MODEL_CACHE:-$HOME/.cache/edgewise/fastembed}"
PORT="${TEST_PORT:-8821}"
RUNNER_PORT="${RUNNER_TEST_PORT:-8841}"
LIVE_PORT="${LIVE_TEST_PORT:-8851}"
DOMAIN=edgewise-api.manideep.info
SITE_ORIGIN=https://edgewise-relate.web.app

WORK="$(mktemp -d "${TMPDIR:-/tmp}/edgewise-release-test.XXXXXX")"
ROOT="$WORK/opt" DATA="$WORK/var" BIN="$WORK/bin"
mkdir -p "$ROOT/releases" "$ROOT/venvs" "$DATA/stores" "$DATA/models" "$BIN" "$WORK/run"
PIDFILE="$WORK/service.pid"
RUNNER_PIDFILE="$WORK/runner.pid"
RSTATE="$WORK/runner-state" RRUN="$WORK/runner-run"
LIVE_PIDFILE="$WORK/live.pid" LSTATE="$WORK/live-state"
mkdir -p "$RSTATE" "$RRUN"

cleanup() {
  if [[ -f "$PIDFILE" ]]; then kill "$(cat "$PIDFILE")" 2>/dev/null || true; fi
  if [[ -f "$RUNNER_PIDFILE" ]]; then kill "$(cat "$RUNNER_PIDFILE")" 2>/dev/null || true; fi
  if [[ -f "$LIVE_PIDFILE" ]]; then kill "$(cat "$LIVE_PIDFILE")" 2>/dev/null || true; fi
  chmod -R u+w "$WORK" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

pass=0 fail=0
check() { local what="$1"; shift; if "$@" >/dev/null 2>&1; then pass=$((pass + 1)); printf '  ok    %s\n' "$what"; else fail=$((fail + 1)); printf '  FAIL  %s\n' "$what"; fi; }

# ---- the unit's command, with the paths moved --------------------------------------------------------
UNIT="$WORK/edgewise.service"
sed -e "s|@DOMAIN@|$DOMAIN|g" -e "s|@APP_PORT@|$PORT|g" -e 's|@MEMORY_HIGH@|1G|g' -e 's|@MEMORY_MAX@|2G|g' \
  "$GCP/vm/edgewise.service.tmpl" |
  sed -e "s|/opt/edgewise|$ROOT|g" -e "s|/var/lib/edgewise|$DATA|g" -e "s|/run/edgewise|$WORK/run|g" >"$UNIT"
# Join the backslash continuations of the ExecStart line, and take the Environment= lines as they are.
EXEC="$(awk '/^ExecStart=/ {sub(/^ExecStart=/, ""); line=$0; while (line ~ /\\$/) {sub(/\\$/, "", line); getline nxt; line = line nxt} print line}' "$UNIT")"
{
  echo '#!/usr/bin/env bash'
  grep '^Environment=' "$UNIT" | sed -e 's/^Environment=//' -e 's/^\(.*\)$/export \1/' |
    sed -e "s|^export EDGEWISE_MODEL_CACHE=.*|export EDGEWISE_MODEL_CACHE=$MODEL_CACHE|"
  echo "cd $ROOT/current/app"
  # The unit names /opt/edgewise/current/venv/bin/python; the scratch folder's venv link points at the venv given.
  echo "exec $EXEC"
} >"$BIN/start-service"
chmod +x "$BIN/start-service"
# The exact command line, for the record:
echo "  unit command: $(printf '%s' "$EXEC" | sed "s|$ROOT|<root>|g; s|$DATA|<data>|g")"

# ---- the compare runner's unit and settings, with the paths moved the same way -----------------------
# Its settings file is the one vm/provision.sh writes (the heredoc, filled in as provision fills it). The
# claude and relate binaries are stand-ins that only say their version.
RUNIT="$WORK/edgewise-runner.service" RENV="$WORK/runner.env"
move() {  # the unit's and the settings' VM paths, under the scratch folder
  sed -e "s|/var/lib/edgewise-runner|$RSTATE|g" -e "s|/run/edgewise-runner|$RRUN|g" -e "s|/opt/edgewise|$ROOT|g" \
    -e "s|/var/lib/edgewise|$DATA|g" -e "s|/opt/claude-code|$WORK/claude-code|g" -e "s|/opt/relate|$WORK/relate|g"
}
sed -e "s|@RUNNER_PORT@|$RUNNER_PORT|g" -e 's|@RUNNER_MEMORY_HIGH@|1G|g' -e 's|@RUNNER_MEMORY_MAX@|2G|g' \
  -e 's|@RUNNER_SECRET_NAME@|edgewise-claude-token|g' "$GCP/vm/edgewise-runner.service.tmpl" | move >"$RUNIT"
sed -n '/^ *cat >\/etc\/edgewise\/runner.env <<EOF$/,/^EOF$/p' "$GCP/vm/provision.sh" | sed -e '1d' -e '$d' |
  sed -e "s|[$][{]RUNNER_PORT[}]|$RUNNER_PORT|g" -e 's|[$][{]RUNNER_ORIGINS[}]||g' | move >"$RENV"
mkdir -p "$WORK/claude-code/bin" "$WORK/relate/bin"
printf '#!/bin/sh\necho "2.1.340 (Claude Code)"\n' >"$WORK/claude-code/bin/claude"
printf '#!/bin/sh\necho "Relate v1.6.0"\n' >"$WORK/relate/bin/relate"
chmod +x "$WORK/claude-code/bin/claude" "$WORK/relate/bin/relate"
RUNNER_EXEC="$(sed -n 's/^ExecStart=//p' "$RUNIT")"
{
  echo '#!/usr/bin/env bash'
  # systemd gives a User= service its home; then the unit's Environment= lines, then its EnvironmentFile=s.
  echo "export HOME=$RSTATE"
  grep '^Environment=' "$RUNIT" | sed -e 's/^Environment=//' -e 's/^/export /'
  echo "set -a"
  echo ". $RENV"
  echo "[[ -f $WORK/runner.local.env ]] && . $WORK/runner.local.env"
  echo "[[ -f $RRUN/secrets.env ]] && . $RRUN/secrets.env"
  echo "set +a"
  echo "export EDGEWISE_RUNNER_MODEL_CACHE=$MODEL_CACHE"
  echo "cd $(sed -n 's/^WorkingDirectory=//p' "$RUNIT")"
  echo "exec $RUNNER_EXEC"
} >"$BIN/start-runner"
chmod +x "$BIN/start-runner"
echo "  runner unit command: $(printf '%s' "$RUNNER_EXEC" | sed "s|$ROOT|<root>|g")"

# ---- the live service's unit, with the paths moved the same way ---------------------------------------
# Its own state folder first (it sits under /var/lib/edgewise-live, beside /var/lib/edgewise).
LUNIT="$WORK/edgewise-live.service"
sed -e "s|@LIVE_PORT@|$LIVE_PORT|g" -e "s|@DOMAIN@|$DOMAIN|g" -e 's|@LIVE_MEMORY_HIGH@|1G|g' -e 's|@LIVE_MEMORY_MAX@|2G|g' \
  -e 's|@LIVE_ORIGIN_ARGS@||g' "$GCP/vm/edgewise-live.service.tmpl" |
  sed -e "s|/var/lib/edgewise-live|$LSTATE|g" -e "s|/opt/edgewise|$ROOT|g" -e "s|/var/lib/edgewise|$DATA|g" >"$LUNIT"
LIVE_EXEC="$(awk '/^ExecStart=/ {sub(/^ExecStart=/, ""); line=$0; while (line ~ /\\$/) {sub(/\\$/, "", line); getline nxt; line = line nxt} print line}' "$LUNIT")"
{
  echo '#!/usr/bin/env bash'
  # systemd gives a User= service its home (the edgewise user's is /var/lib/edgewise), makes the
  # StateDirectory= with its mode, then applies the unit's Environment= lines.
  echo "export HOME=$DATA"
  echo "mkdir -p -m 0700 $LSTATE"
  grep '^Environment=' "$LUNIT" | sed -e 's/^Environment=//' -e 's/^/export /' |
    sed -e "s|^export EDGEWISE_MODEL_CACHE=.*|export EDGEWISE_MODEL_CACHE=$MODEL_CACHE|"
  echo "cd $(sed -n 's/^WorkingDirectory=//p' "$LUNIT")"
  echo "exec $LIVE_EXEC"
} >"$BIN/start-live"
chmod +x "$BIN/start-live"
echo "  live unit command: $(printf '%s' "$LIVE_EXEC" | sed "s|$ROOT|<root>|g; s|$LSTATE|<state>|g; s|$DATA|<data>|g")"

cat >"$BIN/systemctl" <<SC
#!/usr/bin/env bash
# A stand-in for systemctl that knows three units: edgewise.service, edgewise-runner.service and
# edgewise-live.service.
unit=edgewise.service
for a in "\$@"; do case "\$a" in *.service) unit="\$a" ;; esac; done
if [[ "\$unit" == edgewise-runner.service ]]; then
  pidfile="$RUNNER_PIDFILE" start="$BIN/start-runner" log="$WORK/runner.log"
elif [[ "\$unit" == edgewise-live.service ]]; then
  pidfile="$LIVE_PIDFILE" start="$BIN/start-live" log="$WORK/live.log"
else
  pidfile="$PIDFILE" start="$BIN/start-service" log="$WORK/service.log"
fi
case "\$1" in
  restart | start)
    if [[ -f "\$pidfile" ]]; then
      pid="\$(cat "\$pidfile")"; kill "\$pid" 2>/dev/null || true
      for _ in 1 2 3 4 5 6; do kill -0 "\$pid" 2>/dev/null || break; sleep 1; done
      kill -9 "\$pid" 2>/dev/null || true
    fi
    # systemd starts a unit with none of the caller's open files; release.sh holds its lock on fd 9, so a
    # service started from a release must not keep that lock open after the release ends.
    nohup "\$start" 9>&- >>"\$log" 2>&1 &
    echo \$! >"\$pidfile" ;;
  stop)
    if [[ -f "\$pidfile" ]]; then kill "\$(cat "\$pidfile")" 2>/dev/null || true; rm -f "\$pidfile"; fi ;;
  is-enabled)
    # The runner and the live service are enabled once the test says so; the service is not asked.
    [[ ( "\$unit" == edgewise-runner.service && -e "$WORK/runner-enabled" ) ||
       ( "\$unit" == edgewise-live.service && -e "$WORK/live-enabled" ) ]]; exit \$? ;;
esac
exit 0
SC
chmod +x "$BIN/systemctl"

# ---- packages ----------------------------------------------------------------------------------------
PATHS=(src scopes pyproject.toml LICENSE edgewise.schema.toml pawl.schema.toml world-v2.schema.toml deploy/gcp/demo-links.toml)
good="$WORK/good.tar.gz"
git -C "$REPO" archive --format=tar.gz -o "$good" HEAD -- "${PATHS[@]}"
mkdir "$WORK/bad-tree"
tar -xzf "$good" -C "$WORK/bad-tree"
# A release whose manifest names a scope that does not exist: the service must refuse to start.
sed -i.bak 's|scope-crew.toml|no-such-scope.toml|' "$WORK/bad-tree/deploy/gcp/demo-links.toml"
rm -f "$WORK/bad-tree/deploy/gcp/demo-links.toml.bak"
tar -czf "$WORK/bad.tar.gz" -C "$WORK/bad-tree" .
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }

store="$WORK/up-demo.rl"; cp "$STORE_SRC" "$store"
corrupt="$WORK/up-corrupt.rl"; head -c 8192 /dev/zero >"$corrupt"

release() {  # release <args...>: run release.sh the way the VM would, with the scratch folder
  env EDGEWISE_ROOT="$ROOT" EDGEWISE_DATA="$DATA" EDGEWISE_LOG="$WORK/releases.log" EDGEWISE_LOCK="$WORK/lock" \
    EDGEWISE_ENVFILE=/nonexistent DOMAIN="$DOMAIN" APP_PORT="$PORT" RUNNER_PORT="$RUNNER_PORT" LIVE_PORT="$LIVE_PORT" HEALTH_WAIT_SECONDS=45 \
    SYSTEMCTL="$BIN/systemctl" PYTHON="$PY" EDGEWISE_VENV_PREBUILT="$VENV" SKIP_MODEL_WARM=1 \
    bash "$GCP/vm/release.sh" "$@" 2>&1 | sed 's/^/        /'
  return "${PIPESTATUS[0]}"
}
live() { readlink "$ROOT/current" | xargs basename; }
previous() { readlink "$ROOT/previous" | xargs basename; }
healthy() { curl -fsS -m 5 "http://127.0.0.1:$PORT/health" >/dev/null; }

echo "== first release: code and the demo store"
check "release r1 succeeds" release --id r1 --tarball "$good" --tarball-sha "$(sha "$good")" --store "demo=$store:$(sha "$store")"
check "current points at r1" test "$(live)" = r1
check "the demo store link exists and resolves" test -f "$DATA/stores/demo.rl"
check "the service is healthy" healthy
check "the upload was removed after install" test ! -e "$store"
echo "  the service log: $(grep -c . "$WORK/service.log" 2>/dev/null || echo 0) lines"

echo "== the service runs with a read-only code tree and a read-only store folder"
chmod -R a-w "$ROOT/releases/r1/app" "$DATA/stores"
kill "$(cat "$PIDFILE")" 2>/dev/null || true; sleep 1
"$BIN/systemctl" restart edgewise.service
for _ in $(seq 1 40); do healthy && break; sleep 1; done
check "healthy with nothing writable but its own run folder" healthy
check "the link's view answers" curl -fsS -m 10 -H "Host: $DOMAIN" "http://127.0.0.1:$PORT/v/scoped/api/viewer"
check "  and the retired open link has no view (404)" test "$(curl -s -o /dev/null -w '%{http_code}' -H "Host: $DOMAIN" "http://127.0.0.1:$PORT/v/open/api/viewer")" = 404
check "a wrong Host is refused (421)" test "$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: evil.example' "http://127.0.0.1:$PORT/v/scoped/")" = 421
check "GET on an MCP link is 405" test "$(curl -s -o /dev/null -w '%{http_code}' -H "Host: $DOMAIN" "http://127.0.0.1:$PORT/mcp/scoped")" = 405
cat >"$WORK/find.sh" <<'FIND'
#!/usr/bin/env bash
# One MCP session over the scoped link: initialize, then a find (which loads the embedding model, offline).
set -u
base="http://127.0.0.1:$PORT/mcp/scoped"
hdr=(-H "Host: $DOMAIN" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -H 'MCP-Protocol-Version: 2025-06-18')
curl -s -m 60 -X POST "${hdr[@]}" -D "$WORK/h.txt" -o /dev/null \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"0"}}}' "$base"
sid="$(grep -i '^mcp-session-id' "$WORK/h.txt" | tr -d '\r' | cut -d' ' -f2)"
sess=()
if [[ -n "$sid" ]]; then sess=(-H "Mcp-Session-Id: $sid"); fi
curl -s -m 20 -X POST "${hdr[@]}" ${sess[@]+"${sess[@]}"} -o /dev/null -d '{"jsonrpc":"2.0","method":"notifications/initialized"}' "$base"
out="$(curl -s -m 90 -X POST "${hdr[@]}" ${sess[@]+"${sess[@]}"} \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"find","arguments":{"text":"export crash"}}}' "$base")"
printf '%s' "$out" | head -c 300 >"$WORK/find.txt"
printf '%s' "$out" | grep -q '"result"' && ! printf '%s' "$out" | grep -q 'Error executing tool'
FIND
chmod +x "$WORK/find.sh"
check "a find over the scoped link works (loads the embedding model offline)" env WORK="$WORK" PORT="$PORT" DOMAIN="$DOMAIN" "$WORK/find.sh"
if [[ -f "$WORK/find.txt" ]]; then echo "        find answered: $(tr -d '\n' <"$WORK/find.txt" | head -c 160)"; fi
rss="$(ps -o rss= -p "$(cat "$PIDFILE")" 2>/dev/null | tr -d ' ' || true)"
echo "        service resident memory after a find: $((${rss:-0} / 1024)) MB"
chmod -R u+w "$ROOT/releases/r1/app" "$DATA/stores"

echo "== second release: code only"
check "release r2 succeeds" release --id r2 --tarball "$good" --tarball-sha "$(sha "$good")"
check "current points at r2" test "$(live)" = r2
check "previous points at r1" test "$(previous)" = r1
check "the store did not change" test -f "$DATA/stores/demo.rl"
check "the service is healthy" healthy

echo "== a bad release goes back by itself"
if release --id r3 --tarball "$WORK/bad.tar.gz" --tarball-sha "$(sha "$WORK/bad.tar.gz")"; then bad_rc=0; else bad_rc=$?; fi
check "release r3 exits non-zero" test "$bad_rc" -ne 0
check "current is back on r2" test "$(live)" = r2
check "previous is r1 again (a failed release never becomes previous)" test "$(previous)" = r1
check "the failed release was removed" test ! -e "$ROOT/releases/r3"
check "the service is healthy on r2" healthy
check "the failure is in the release log" grep -q "rolling back" "$WORK/releases.log"

echo "== a bad store goes back by itself, and a code-only release does not touch stores"
before="$(readlink "$DATA/stores/demo.rl")"
if release --stores-only --store "demo=$corrupt:$(sha "$corrupt")"; then bad_rc=0; else bad_rc=$?; fi
check "the corrupt store is refused" test "$bad_rc" -ne 0
check "the demo store link is back on the good file" test "$(readlink "$DATA/stores/demo.rl")" = "$before"
check "the code links did not move" test "$(live)" = r2
check "the corrupt store file was removed" test "$(find "$DATA/stores" -maxdepth 1 -name 'demo-*.rl' | wc -l | tr -d ' ')" = 1
check "the service is healthy" healthy

echo "== manual rollback"
check "rollback succeeds" release --rollback
check "current is r1" test "$(live)" = r1
check "previous is r2" test "$(previous)" = r2
check "the service is healthy" healthy

echo "== a checksum mismatch is refused before anything changes"
if release --id r9 --tarball "$good" --tarball-sha deadbeef; then bad_rc=0; else bad_rc=$?; fi
check "wrong tarball checksum is refused" test "$bad_rc" -ne 0
check "nothing changed" test "$(live)" = r1
check "no r9 release was made" test ! -e "$ROOT/releases/r9"

echo "== the compare runner: its unit's command, its settings file, the released tree alone"
RB="http://127.0.0.1:$RUNNER_PORT/api/compare"
runner_pid() { cat "$RUNNER_PIDFILE" 2>/dev/null || echo none; }
runner_says() { curl -fsS -m 5 "$RB/health" 2>/dev/null; }
check "the settings file (provision.sh's) has every line, with the scratch paths" test "$(grep -c '^EDGEWISE_RUNNER_' "$RENV")" -ge 9
check "  it names the scratch store and state folder" bash -c "grep -q '^EDGEWISE_RUNNER_STORE=$DATA/stores/demo.rl$' '$RENV' && grep -q '^EDGEWISE_RUNNER_STATE_DIR=$RSTATE$' '$RENV'"
touch "$WORK/runner-enabled"
check "a release with the runner enabled succeeds (it restarts the runner and waits for its health)" \
  release --id r10 --tarball "$good" --tarball-sha "$(sha "$good")"
check "current is r10" test "$(live)" = r10
check "the runner answers: up, not live (no sign-in token yet)" bash -c "[[ \"\$(curl -fsS -m 5 '$RB/health')\" == '{\"ok\":true,\"live\":false}' ]]"
# From here the release tree and the store folder are read-only, as on the VM, and the runner starts again
# on them: it may write in its own state folder and nowhere else.
chmod -R a-w "$ROOT/releases/r10/app" "$DATA/stores"
"$BIN/systemctl" restart edgewise-runner.service
for _ in $(seq 1 60); do runner_says >/dev/null && break; sleep 1; done
curl -s -m 5 -H "Origin: $SITE_ORIGIN" -D "$WORK/status.h" -o "$WORK/status.json" "$RB/status" || true
check "status, from the site's page: not live, and why" bash -c "grep -q '\"live\":false' '$WORK/status.json' && grep -q 'not signed in' '$WORK/status.json'"
check "status carries the site's CORS header" bash -c "tr -d '\r' <'$WORK/status.h' | grep -qi '^access-control-allow-origin: $SITE_ORIGIN$'"
code="$(curl -s -m 10 -o "$WORK/run.json" -w '%{http_code}' -X POST -H "Origin: $SITE_ORIGIN" -H 'Content-Type: application/json' \
  -d '{"question":"Who owns the launch checklist?"}' "$RB/run" || true)"
check "a question now gets 503 not_live (the page plays the example run)" bash -c "[[ '$code' == 503 ]] && grep -q '\"not_live\"' '$WORK/run.json'"
code="$(curl -s -m 10 -o /dev/null -w '%{http_code}' -X POST -H 'Origin: https://elsewhere.example' -H 'Content-Type: application/json' \
  -d '{"question":"Who owns the launch checklist?"}' "$RB/run" || true)"
check "another site's page is refused (403)" test "$code" = 403
# The token, as edgewise-fetch-secret leaves it (a stand-in: nothing here calls Claude), then a restart, as
# ./ops.sh claude-token does.
printf 'CLAUDE_CODE_OAUTH_TOKEN=%s\n' "stand-in-not-a-token" >"$RRUN/secrets.env"; chmod 600 "$RRUN/secrets.env"
before_pid="$(runner_pid)"
"$BIN/systemctl" restart edgewise-runner.service
check "the restart is a new process" test "$(runner_pid)" != "$before_pid"
for _ in $(seq 1 240); do [[ "$(runner_says)" == *'"live":true'* ]] && break; sleep 1; done
check "with the token there and its store copies made, it goes live" bash -c "[[ \"\$(curl -fsS -m 5 '$RB/health')\" == *'\"live\":true'* ]]"
ready="$(find "$RSTATE/stores" -name ready.json 2>/dev/null | head -n 1)"
check "the copies are in its state folder, read-only" bash -c "[[ -n '$ready' ]] && d=\$(dirname '$ready') && [[ ! -w \"\$d/open.rl\" && ! -w \"\$d/scoped.rl\" ]]"
check "the crew region holds no private item" bash -c "grep -q '\"private_inside\": 0' '$ready'"
check "the store copies are exact: the open one is the published store" bash -c "[[ \$(shasum -a 256 \"\$(dirname '$ready')/open.rl\" | cut -d' ' -f1) == \$(shasum -a 256 '$DATA/stores/demo.rl' | cut -d' ' -f1) ]]"
# The runner's own check, as edgewise-runner-ctl runs it: same code, same settings, same token.
(
  set -a
  # shellcheck source=/dev/null # written by this test: the runner.env provision.sh would write
  . "$RENV"
  # shellcheck source=/dev/null # written by the stand-in token fetch above
  . "$RRUN/secrets.env"
  set +a
  export EDGEWISE_RUNNER_MODEL_CACHE="$MODEL_CACHE" HOME="$RSTATE" PYTHONPATH="$ROOT/current/app/src"
  cd "$RSTATE" && "$ROOT/current/venv/bin/python" -m edgewise.runner check
) >"$WORK/check.out" 2>&1 && check_rc=0 || check_rc=$?
sed 's/^/        /' "$WORK/check.out"
check "its check says a run could start now" test "$check_rc" -eq 0
check "  claude and relate are the pinned versions" bash -c "grep -q '^ok  claude: 2.1.340 (Claude Code)$' '$WORK/check.out' && grep -q '^ok  relate: Relate v1.6.0$' '$WORK/check.out'"
check "  the token is present and not shown" bash -c "grep -q '^ok  sign-in token: present (not shown)$' '$WORK/check.out' && ! grep -q stand-in-not-a-token '$WORK/check.out'"
check "  the store copies are ready, with no private item in the crew region" grep -q '^ok  store copies: ready, crew region .* with 0 private items inside$' "$WORK/check.out"
check "the token is in no log" bash -c "! grep -q stand-in-not-a-token '$WORK/runner.log' '$WORK/releases.log' '$WORK/service.log'"
chmod -R u+w "$ROOT/releases/r10/app" "$DATA/stores"
rss="$(ps -o rss= -p "$(runner_pid)" 2>/dev/null | tr -d ' ' || true)"
echo "        runner resident memory, live and idle: $((${rss:-0} / 1024)) MB"
echo "  the runner log: $(grep -c . "$WORK/runner.log" 2>/dev/null || echo 0) lines"

echo "== the live service: its unit's command, the released store (a copy), through a release"
LB="http://127.0.0.1:$LIVE_PORT"
if ! (cd "$WORK" && PYTHONPATH="$ROOT/current/app/src" "$PY" -m edgewise.runner live --help) >"$WORK/live-help.out" 2>&1; then
  echo "  skip  the live service's checks: 'python -m edgewise.runner live --help' fails on the released tree"
  echo "        (HEAD has no live service yet). Run this test again once that code is merged."
else
  live_ready() { curl -fsS -m 5 -H "Host: $DOMAIN" "$LB/api/live/health" 2>/dev/null | grep -q '"ready": *true'; }
  touch "$WORK/live-enabled"
  check "a release with the live service enabled succeeds (it restarts it and waits for ready)" \
    release --id r11 --tarball "$good" --tarball-sha "$(sha "$good")"
  check "current is r11" test "$(live)" = r11
  check "the live service says ready" live_ready
  # From here the release tree and the store folder are read-only, as on the VM; the live service starts
  # again on them and may write only in its state folder.
  chmod -R a-w "$ROOT/releases/r11/app" "$DATA/stores"
  "$BIN/systemctl" restart edgewise-live.service
  for _ in $(seq 1 120); do live_ready && break; sleep 1; done
  check "ready again with nothing writable but its state folder" live_ready
  check "its state folder is the owner's alone (0700)" bash -c "[[ \$(stat -c %a '$LSTATE' 2>/dev/null || stat -f %Lp '$LSTATE') == 700 ]]"
  q='which tickets is QRY-49 blocked by?'
  code="$(curl -s -m 30 -G --data-urlencode "q=$q" -H "Host: $DOMAIN" -o "$WORK/brief.json" -w '%{http_code}' "$LB/api/brief" || true)"
  check "the done-when question answers 200" test "$code" = 200
  sides() {  # sides <side>: the item keys of that side of the brief, one per line
    "$PY" -c 'import json, sys; print("\n".join(i.get("key", "") for i in json.load(open(sys.argv[1]))["sides"][sys.argv[2]]["items"]))' "$WORK/brief.json" "$1"
  }
  scoped_keys=" $(sides scoped 2>/dev/null | tr '\n' ' ')"
  open_keys=" $(sides open 2>/dev/null | tr '\n' ' ')"
  echo "        scoped:$scoped_keys"
  echo "        open:  $open_keys"
  check "  the scoped side holds QRY-112 and TLY-7" bash -c "[[ '$scoped_keys' == *' QRY-112 '* && '$scoped_keys' == *' TLY-7 '* ]]"
  check "  and no Leadership item" bash -c "[[ '$scoped_keys' == *' QRY-49 '* && '$scoped_keys' != *' LDR-'* ]]"
  check "  the open side holds LDR-13" bash -c "[[ '$open_keys' == *' LDR-13 '* ]]"
  # /api/live/health answers any Host, like the relay's /health (a health check needs no name); the
  # rest is held to --public-host.
  check "a wrong Host gets 421" test "$(curl -s -m 10 -o /dev/null -w '%{http_code}' -H 'Host: evil.example' "$LB/api/brief/runs/none")" = 421
  check "  and the right one reaches the service (an unknown run: 404)" test "$(curl -s -m 10 -o /dev/null -w '%{http_code}' -H "Host: $DOMAIN" "$LB/api/brief/runs/none")" = 404
  head -c 71680 /dev/zero | tr '\0' 'a' >"$WORK/big.json"
  code="$(curl -s -m 20 -o /dev/null -w '%{http_code}' -X POST -H "Host: $DOMAIN" -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' --data-binary "@$WORK/big.json" "$LB/mcp/scoped" || true)"
  check "an MCP POST of 70 KB gets 413 ($code)" test "$code" = 413
  code="$(curl -s -m 10 -o "$WORK/retired.json" -w '%{http_code}' -X POST -H "Host: $DOMAIN" -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' "$LB/mcp/open" || true)"
  check "the retired /mcp/open gets 410, naming the scoped link ($code)" bash -c "[[ '$code' == 410 ]] && grep -qF '\"code\":\"retired\"' '$WORK/retired.json' && grep -qF 'https://$DOMAIN/mcp/scoped' '$WORK/retired.json'"
  codes=""
  for _ in $(seq 1 21); do
    codes+=" $(curl -s -m 30 -G --data-urlencode "q=$q" -H "Host: $DOMAIN" -o /dev/null -w '%{http_code}' "$LB/api/brief" || true)"
  done
  check "21 quick questions from one address: the last ones get 429" bash -c "[[ '$codes' == *' 429'* && '${codes##* }' == 429 ]]"
  echo "        status codes:$codes"
  rss="$(ps -o rss= -p "$(cat "$LIVE_PIDFILE")" 2>/dev/null | tr -d ' ' || true)"
  echo "        live service resident memory after these: $((${rss:-0} / 1024)) MB"
  "$BIN/systemctl" stop edgewise-live.service; sleep 1
  # The journal on the VM is this log: everything the service wrote to stdout and stderr.
  hits="$(grep -rlaF -e "$q" -e 'QRY-49 blocked' -e 'QRY-49%20blocked' -e 'QRY-49+blocked' "$WORK/live.log" "$LSTATE" "$WORK/releases.log" 2>/dev/null || true)"
  hits="$(printf '%s' "$hits" | grep -c . || true)"
  check "the question's text is in no log and nowhere in the state folder (0 files: $hits)" test "$hits" = 0
  check "  the state folder was written (the receipts are there to search)" bash -c "[[ -n \"\$(find '$LSTATE' -type f -size +0 | head -n 1)\" ]]"
  chmod -R u+w "$ROOT/releases/r11/app" "$DATA/stores"
  echo "  the live service log: $(grep -c . "$WORK/live.log" 2>/dev/null || true) lines"
fi

echo
printf '%d passed, %d failed\n' "$pass" "$fail"
[[ "$fail" == 0 ]]
