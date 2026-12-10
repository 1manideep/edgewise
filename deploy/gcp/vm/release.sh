#!/usr/bin/env bash
# Runs ON THE VM, as root: puts a new release (code and/or stores) live, checks it, and goes back if the
# check fails. Started by deploy/gcp/update.sh over SSH; installed as /usr/local/sbin/edgewise-release.
#
#   edgewise-release --id ID --tarball PATH --tarball-sha SHA256 [--store NAME=PATH:SHA256 ...]
#   edgewise-release --stores-only [--store NAME=PATH:SHA256 ...]
#   edgewise-release --rollback [--rollback-store NAME ...]
#
# Layout (everything under /opt/edgewise is code; everything under /var/lib/edgewise is data):
#   /opt/edgewise/releases/<id>/app      the extracted source tree (src, scopes, schemas, deploy/gcp)
#   /opt/edgewise/releases/<id>/venv     a symlink to /opt/edgewise/venvs/<hash of the pinned dependencies>
#   /opt/edgewise/current                a symlink to the live release; switched with one rename
#   /opt/edgewise/previous               the release before it, for --rollback
#   /var/lib/edgewise/stores/NAME-<sha>.rl, NAME.rl (the live one, a symlink), NAME.rl.prev (the one before)
#
# The swap is a rename of a symlink, so a request never sees half a release. The service restarts onto it,
# is checked three ways (liveness, a link's own view, a real MCP call), and on any failure the symlinks go
# back and the service restarts on what it was running before. The compare runner and the live service,
# when they are enabled, run the same code: each restarts with the service, must answer its own health
# check too, and goes back with it. The live service reads the demo store directly, so a store-only
# release restarts it as well.
#
# Paths and commands can be redirected for tests (EDGEWISE_ROOT, EDGEWISE_DATA, SYSTEMCTL, RUN_AS,
# EDGEWISE_VENV_PREBUILT, SKIP_MODEL_WARM); on the VM none of them is set.

set -Eeuo pipefail
umask 022

ROOT="${EDGEWISE_ROOT:-/opt/edgewise}"
DATA="${EDGEWISE_DATA:-/var/lib/edgewise}"
LOGFILE="${EDGEWISE_LOG:-/var/log/edgewise/releases.log}"
LOCKFILE="${EDGEWISE_LOCK:-/run/edgewise-release.lock}"
SYSTEMCTL="${SYSTEMCTL:-systemctl}"
RUN_AS="${RUN_AS:-runuser -u edgewise --}"
PYTHON="${PYTHON:-python3.13}"
ENVFILE="${EDGEWISE_ENVFILE:-/etc/edgewise/deploy.env}"
KEEP_RELEASES=3
KEEP_STORES=2

if [[ -f "$ENVFILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENVFILE"
fi
: "${DOMAIN:?DOMAIN is not set (provision.sh writes $ENVFILE)}"
: "${APP_PORT:=8820}"
: "${RUNNER_PORT:=8840}"
: "${LIVE_PORT:=8850}"
BASE="http://127.0.0.1:${APP_PORT}"
RUNNER_BASE="http://127.0.0.1:${RUNNER_PORT}"
LIVE_BASE="http://127.0.0.1:${LIVE_PORT}"

log() {
  local line
  line="$(date -u +%Y-%m-%dT%H:%M:%SZ) $*"
  printf '%s\n' "$line" >&2
  if mkdir -p "$(dirname "$LOGFILE")" 2>/dev/null; then printf '%s\n' "$line" >>"$LOGFILE" 2>/dev/null || true; fi
}
die() { log "FAILED: $*"; exit 1; }

# ---- arguments ---------------------------------------------------------------------------------------
ID="" TARBALL="" TARBALL_SHA="" STORES_ONLY=0 ROLLBACK=0
STORES=()
ROLLBACK_STORES=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --id) ID="$2"; shift 2 ;;
    --tarball) TARBALL="$2"; shift 2 ;;
    --tarball-sha) TARBALL_SHA="$2"; shift 2 ;;
    --store) STORES+=("$2"); shift 2 ;;
    --stores-only) STORES_ONLY=1; shift ;;
    --rollback) ROLLBACK=1; shift ;;
    --rollback-store) ROLLBACK_STORES+=("$2"); shift 2 ;;
    *) die "unknown option $1" ;;
  esac
done
if [[ "$ROLLBACK" == 0 && "$STORES_ONLY" == 0 ]]; then
  [[ -n "$ID" && -n "$TARBALL" && -n "$TARBALL_SHA" ]] || die "--id, --tarball and --tarball-sha are required"
  [[ "$ID" =~ ^[A-Za-z0-9._-]+$ ]] || die "release id has odd characters"
fi

# ---- one release at a time (the health timer keeps out of the way while this lock is held) -----------
if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCKFILE"
  flock -n 9 || die "another release is running"
else
  mkdir "$LOCKFILE.d" 2>/dev/null || die "another release is running"
  trap 'rmdir "$LOCKFILE.d" 2>/dev/null || true' EXIT
fi

sha256_file() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

# ---- health: three ways, all must pass ---------------------------------------------------------------
wait_healthy() {
  local start=$SECONDS
  local deadline=$((start + ${HEALTH_WAIT_SECONDS:-120}))
  until curl -fsS -m 3 -o /dev/null "$BASE/health" 2>/dev/null; do
    if ((SECONDS >= deadline)); then log "no answer from /health after ${HEALTH_WAIT_SECONDS:-120}s"; return 1; fi
    sleep 1
  done
  # A link's own view of the UI: proves the store opened, the grants were issued and the scopes passed
  # the fence check.
  local code
  code="$(curl -s -m 15 -o /dev/null -w '%{http_code}' -H "Host: $DOMAIN" "$BASE/v/open/api/viewer" || true)"
  [[ "$code" == 200 ]] || { log "the open link's view answered $code, not 200"; return 1; }
  code="$(curl -s -m 15 -o /dev/null -w '%{http_code}' -H "Host: $DOMAIN" "$BASE/v/scoped/api/viewer" || true)"
  [[ "$code" == 200 ]] || { log "the scoped link's view answered $code, not 200"; return 1; }
  # A real MCP call over the scoped link: initialize must come back as a result.
  local body
  body="$(curl -s -m 20 -X POST -H "Host: $DOMAIN" -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' -H 'MCP-Protocol-Version: 2025-06-18' \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"release-check","version":"0"}}}' \
    "$BASE/mcp/scoped" || true)"
  [[ "$body" == *'"result"'* ]] || { log "the scoped MCP link did not answer initialize"; return 1; }
  # The compare runner: its process answers (whether it is live, signed in and with its store copies made,
  # is its own business: the page plays the example run until it is).
  if runner_enabled; then
    until curl -fsS -m 3 -o /dev/null "$RUNNER_BASE/api/compare/health" 2>/dev/null; do
      if ((SECONDS >= deadline)); then log "no answer from the compare runner's /api/compare/health"; return 1; fi
      sleep 1
    done
  fi
  # The live service: it loads the store and the embedding model before it says ready, which takes longer
  # than the relay, and longer still on the first release, when the relay, the runner (copying two stores)
  # and the live service all warm up at once on 2 vCPUs. Its own clock: up to LIVE_WAIT_SECONDS from the
  # start of this check, 300 s by default. That is the health timer's LIVE_WARM_SECONDS
  # (vm/edgewise-healthcheck), the time it gives a live service to load before "ready": false counts as a
  # miss: a release never rolls back a start the timer would still call healthy.
  if live_enabled; then
    local live_wait="${LIVE_WAIT_SECONDS:-300}"
    local live_deadline=$((start + live_wait))
    ((live_deadline > deadline)) || live_deadline=$deadline
    until curl -fsS -m 3 -H "Host: $DOMAIN" "$LIVE_BASE/api/live/health" 2>/dev/null | grep -q '"ready": *true'; do
      if ((SECONDS >= live_deadline)); then log "the live service did not say ready on /api/live/health within ${live_wait}s"; return 1; fi
      sleep 1
    done
  fi
  return 0
}

runner_enabled() { "$SYSTEMCTL" is-enabled --quiet edgewise-runner.service 2>/dev/null; }
live_enabled() { "$SYSTEMCTL" is-enabled --quiet edgewise-live.service 2>/dev/null; }
restart_service() {
  "$SYSTEMCTL" restart edgewise.service || return 1
  if runner_enabled; then "$SYSTEMCTL" restart edgewise-runner.service || return 1; fi
  if live_enabled; then "$SYSTEMCTL" restart edgewise-live.service || return 1; fi
  return 0
}

link_swap() {  # link_swap <target> <link>: point <link> at <target> with one atomic rename
  local target="$1" link="$2"
  ln -sfn "$target" "$link.new"
  mv -T "$link.new" "$link" 2>/dev/null || { rm -f "$link"; mv "$link.new" "$link"; }
}

# ---- rollback ----------------------------------------------------------------------------------------
# Manual rollback (--rollback): the code swaps with /opt/edgewise/previous, and each store named with
# --rollback-store swaps with its .prev. Running it twice goes forward again.
do_rollback() {
  local why="$1"; shift
  log "rolling back ($why)"
  local restored=0 live prior name live_store prior_store
  if [[ -L "$ROOT/previous" ]]; then
    live="$(readlink "$ROOT/current" 2>/dev/null || true)"
    prior="$(readlink "$ROOT/previous")"
    link_swap "$prior" "$ROOT/current"
    if [[ -n "$live" ]]; then link_swap "$live" "$ROOT/previous"; fi
    restored=1
  fi
  for name in "$@"; do
    if [[ ! -L "$DATA/stores/$name.rl.prev" ]]; then log "store $name has no previous version"; continue; fi
    live_store="$(readlink "$DATA/stores/$name.rl" 2>/dev/null || true)"
    prior_store="$(readlink "$DATA/stores/$name.rl.prev")"
    link_swap "$prior_store" "$DATA/stores/$name.rl"
    if [[ -n "$live_store" ]]; then link_swap "$live_store" "$DATA/stores/$name.rl.prev"; fi
    restored=1
  done
  if [[ "$restored" == 0 ]]; then die "there is nothing to go back to"; fi
  restart_service || true
  if wait_healthy; then
    log "rolled back; the service is healthy on $(readlink "$ROOT/current")"
  else
    log "ROLLBACK DID NOT RECOVER THE SERVICE; look at: journalctl -u edgewise -u edgewise-runner -u edgewise-live -n 100"
    return 1
  fi
}

# Automatic rollback, when this run's own release failed its checks: put every link exactly where this run
# found it (not a swap, so a failed release never becomes "previous"), delete what this run made, restart.
auto_rollback() {
  log "rolling back ($1)"
  if [[ -n "$NEW_RELEASE" ]]; then
    if [[ -n "$OLD_CURRENT" ]]; then link_swap "$OLD_CURRENT" "$ROOT/current"; else rm -f "$ROOT/current"; fi
    if [[ -n "$OLD_PREVIOUS" ]]; then link_swap "$OLD_PREVIOUS" "$ROOT/previous"; else rm -f "$ROOT/previous"; fi
    rm -rf "$NEW_RELEASE"
  fi
  local i=0 name
  for name in ${SWAPPED[@]+"${SWAPPED[@]}"}; do
    if [[ -n "${OLD_LIVE[$i]}" ]]; then link_swap "${OLD_LIVE[$i]}" "$DATA/stores/$name.rl"; else rm -f "$DATA/stores/$name.rl"; fi
    if [[ -n "${OLD_PREV[$i]}" ]]; then link_swap "${OLD_PREV[$i]}" "$DATA/stores/$name.rl.prev"; else rm -f "$DATA/stores/$name.rl.prev"; fi
    i=$((i + 1))
  done
  local f
  for f in ${CREATED_FILES[@]+"${CREATED_FILES[@]}"}; do rm -f "$f"; done
  if [[ ! -L "$ROOT/current" || ! -L "$DATA/stores/demo.rl" ]]; then
    log "this was the first release, so there is nothing to go back to; the service is stopped"
    "$SYSTEMCTL" stop edgewise.service || true
    if runner_enabled; then "$SYSTEMCTL" stop edgewise-runner.service || true; fi
    if live_enabled; then "$SYSTEMCTL" stop edgewise-live.service || true; fi
    return 1
  fi
  restart_service || true
  if wait_healthy; then
    log "rolled back; the service is healthy again on $(readlink "$ROOT/current")"
  else
    log "ROLLBACK DID NOT RECOVER THE SERVICE; look at: journalctl -u edgewise -u edgewise-runner -u edgewise-live -n 100"
    return 1
  fi
}

if [[ "$ROLLBACK" == 1 ]]; then
  if [[ ${#ROLLBACK_STORES[@]} -eq 0 && ! -L "$ROOT/previous" ]]; then die "there is no previous release to go back to"; fi
  do_rollback "asked to" ${ROLLBACK_STORES[@]+"${ROLLBACK_STORES[@]}"}
  exit $?
fi

# ---- 1. code -----------------------------------------------------------------------------------------
NEW_RELEASE=""
if [[ "$STORES_ONLY" == 0 ]]; then
  log "release $ID: verifying the upload"
  [[ -f "$TARBALL" ]] || die "no tarball at $TARBALL"
  [[ "$(sha256_file "$TARBALL")" == "$TARBALL_SHA" ]] || die "the tarball's checksum does not match what was sent"

  NEW_RELEASE="$ROOT/releases/$ID"
  if [[ -e "$NEW_RELEASE" ]]; then die "release $ID already exists"; fi
  rm -rf "$ROOT"/releases/.stage-*
  stage="$ROOT/releases/.stage-$ID"
  rm -rf "$stage"
  mkdir -p "$stage/app"
  tar -xzf "$TARBALL" --no-same-owner -C "$stage/app"
  [[ -f "$stage/app/pyproject.toml" && -d "$stage/app/src/edgewise" ]] || die "the tarball is not an Edgewise source tree"
  [[ -f "$stage/app/deploy/gcp/demo-links.toml" ]] || die "the tarball has no deploy/gcp/demo-links.toml"

  # The pinned dependencies, straight from pyproject.toml. One virtualenv per distinct set, shared by every
  # release that pins the same, so an ordinary code update installs nothing.
  "$PYTHON" - "$stage/app/pyproject.toml" >"$stage/requirements.txt" <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    deps = tomllib.load(f)["project"]["dependencies"]
print("\n".join(deps))
PY
  req_hash="$( ( "$PYTHON" --version; cat "$stage/requirements.txt" ) | { sha256sum 2>/dev/null || shasum -a 256; } | cut -c1-12)"
  venv="$ROOT/venvs/$req_hash"
  if [[ -n "${EDGEWISE_VENV_PREBUILT:-}" ]]; then
    venv="$EDGEWISE_VENV_PREBUILT"
    log "using the prebuilt virtualenv $venv"
  elif [[ -x "$venv/bin/python" && -f "$venv/.complete" ]]; then
    log "dependencies unchanged ($req_hash): reusing the virtualenv"
  else
    log "installing dependencies ($req_hash)"
    rm -rf "$venv"
    "$PYTHON" -m venv "$venv"
    "$venv/bin/python" -m pip install --quiet --no-input --disable-pip-version-check \
      --cache-dir /var/cache/edgewise-pip -r "$stage/requirements.txt" || { rm -rf "$venv"; die "pip could not install the dependencies"; }
    touch "$venv/.complete"
  fi
  ln -s "$venv" "$stage/venv"

  # The code must import under the exact interpreter and path the service will use.
  PYTHONPATH="$stage/app/src" PYTHONDONTWRITEBYTECODE=1 "$venv/bin/python" -c "import edgewise.cli" \
    || die "the new code does not import with its dependencies"
  "$venv/bin/python" -m compileall -q "$stage/app/src" >/dev/null || true

  # The embedding model (pinned, checksum-verified by the code) is cached once; the service runs offline.
  # HF_HOME: the Hugging Face downloader keeps its own scratch files (xet logs and chunks) there; the
  # service user cannot write its home folder, so they go beside the model, in a folder it owns.
  if [[ -z "${SKIP_MODEL_WARM:-}" ]]; then
    log "making sure the embedding model is cached"
    # shellcheck disable=SC2086
    $RUN_AS env EDGEWISE_MODEL_CACHE="$DATA/models" HF_HOME="$DATA/models/.hf-home" \
      PYTHONPATH="$stage/app/src" PYTHONDONTWRITEBYTECODE=1 \
      "$venv/bin/python" -c "from edgewise.embed import FastEmbedder; FastEmbedder().embed_query('warm up')" \
      || die "the embedding model could not be loaded or downloaded"
  fi
  mv "$stage" "$NEW_RELEASE"
  chmod -R go-w "$NEW_RELEASE/app" 2>/dev/null || true
fi

# ---- 2. stores ---------------------------------------------------------------------------------------
pending_swaps=()   # "name|new target file name"
CREATED_FILES=()
for spec in ${STORES[@]+"${STORES[@]}"}; do
  name="${spec%%=*}"; rest="${spec#*=}"; path="${rest%:*}"; sha="${rest##*:}"
  [[ "$name" =~ ^[a-z][a-z0-9-]{1,31}$ ]] || die "store name $name is not lowercase letters, digits and hyphens"
  [[ -f "$path" ]] || die "no store file at $path"
  [[ "$(sha256_file "$path")" == "$sha" ]] || die "the $name store's checksum does not match what was sent"
  dest="$DATA/stores/$name-${sha:0:12}.rl"
  if [[ ! -e "$dest" ]]; then
    install -m 0640 -o root -g "$(id -gn edgewise 2>/dev/null || echo root)" "$path" "$dest.part" 2>/dev/null \
      || { cp "$path" "$dest.part" && chmod 0640 "$dest.part"; }
    mv "$dest.part" "$dest"
    CREATED_FILES+=("$dest")
  fi
  rm -f "$path"
  pending_swaps+=("$name|$(basename "$dest")")
  log "store $name: $(basename "$dest")"
done

# A first deploy needs a demo store, and the check comes before anything is switched.
if [[ ! -L "$DATA/stores/demo.rl" ]]; then
  have_demo=0
  for swap in ${pending_swaps[@]+"${pending_swaps[@]}"}; do [[ "${swap%%|*}" == demo ]] && have_demo=1; done
  [[ "$have_demo" == 1 ]] || die "there is no demo store yet: pass --store demo=<path>"
fi

# ---- 3. the swap ---------------------------------------------------------------------------------------
OLD_CURRENT="$(readlink "$ROOT/current" 2>/dev/null || true)"
OLD_PREVIOUS="$(readlink "$ROOT/previous" 2>/dev/null || true)"
OLD_LIVE=() OLD_PREV=()
if [[ -n "$NEW_RELEASE" ]]; then
  if [[ -L "$ROOT/current" ]]; then link_swap "$(readlink "$ROOT/current")" "$ROOT/previous"; fi
  link_swap "$NEW_RELEASE" "$ROOT/current"
fi
SWAPPED=()
for swap in ${pending_swaps[@]+"${pending_swaps[@]}"}; do
  name="${swap%%|*}"; file="${swap#*|}"
  SWAPPED+=("$name")
  OLD_LIVE+=("$(readlink "$DATA/stores/$name.rl" 2>/dev/null || true)")
  OLD_PREV+=("$(readlink "$DATA/stores/$name.rl.prev" 2>/dev/null || true)")
  if [[ -L "$DATA/stores/$name.rl" ]]; then link_swap "$(readlink "$DATA/stores/$name.rl")" "$DATA/stores/$name.rl.prev"; fi
  link_swap "$file" "$DATA/stores/$name.rl"
done

# ---- 4. restart and check ------------------------------------------------------------------------------
log "restarting the service"
restart_service || { auto_rollback "the service would not start" || true; exit 1; }
if wait_healthy; then
  log "healthy on $(readlink "$ROOT/current")"
else
  auto_rollback "the new release failed its health check" || true
  exit 1
fi
# The race server, once it exists, reads the million store and the same code: restart it with them.
if "$SYSTEMCTL" is-enabled --quiet edgewise-race.service 2>/dev/null; then
  "$SYSTEMCTL" restart edgewise-race.service || log "warning: edgewise-race.service did not restart"
fi

# ---- 5. tidy ------------------------------------------------------------------------------------------
keep_newest() {  # keep_newest <glob dir> <count> <protected paths...>: remove all but the newest N
  local dir="$1" n="$2"; shift 2
  local item count=0 p skip
  while IFS= read -r item; do
    skip=0
    for p in "$@"; do [[ -n "$p" && "$item" == "$p" ]] && skip=1; done
    ((count += 1))
    if ((count > n && skip == 0)); then rm -rf "$item"; log "removed old $(basename "$item")"; fi
  done < <(ls -1dt "$dir"/* 2>/dev/null)
}
keep_newest "$ROOT/releases" "$KEEP_RELEASES" \
  "$(readlink "$ROOT/current" 2>/dev/null || true)" "$(readlink "$ROOT/previous" 2>/dev/null || true)"
for link in "$DATA"/stores/*.rl; do
  [[ -L "$link" ]] || continue
  name="$(basename "$link" .rl)"
  live="$DATA/stores/$(readlink "$link")"
  prior=""; [[ -L "$link.prev" ]] && prior="$DATA/stores/$(readlink "$link.prev")"
  count=0
  while IFS= read -r old; do
    ((count += 1))
    if ((count > KEEP_STORES)) && [[ "$old" != "$live" && "$old" != "$prior" ]]; then rm -f "$old"; log "removed old store $(basename "$old")"; fi
  done < <(ls -1t "$DATA/stores/$name"-*.rl 2>/dev/null)
done
log "done"
