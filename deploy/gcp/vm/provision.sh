#!/usr/bin/env bash
# Runs ON THE VM, as root, once (and again whenever this folder changes: every step is idempotent).
# Started from the laptop by deploy/gcp/provision.sh, which copies this folder over first.
#
#   DOMAIN=edgewise-api.manideep.info ACME_EMAIL= APP_PORT=8820 SECRET_NAME=edgewise-api-key \
#     bash provision.sh
#
# What it sets up: Python 3.13, a dedicated user, the folder layout, a small swap file, the systemd
# service (restart, memory limits, sandbox), Caddy with automatic HTTPS, a health timer, log limits,
# automatic security updates, and the (disabled) slot for the race server.
# With LIVE=on, also the live service (briefs, fence counts, the public MCP links): its unit (restart,
# memory limits, sandbox, its own state folder) and its Caddy route at /api/brief*, /api/fence*,
# /api/live/* and /mcp/*.
# With RUNNER=on, also the compare runner: Claude Code and Relate (pinned, checked), its own user, its
# service (restart, memory limits, sandbox, the sign-in token from Secret Manager at start), its Caddy
# route at /api/compare/*, and a helper to check it and run one question from a shell.
# Idle stop is installed but off unless IDLE_STOP_MIN is set (first provision) or ./ops.sh idle-stop says so.
# The schedule (go-live, stop-at) is installed and takes the times already in the VM's metadata; a
# re-provision never clears a schedule that is set (./ops.sh schedule).
# It installs no application code: ./update.sh does that, so this step never needs a store.

set -Eeuo pipefail

: "${DOMAIN:?DOMAIN is required}"
: "${APP_PORT:=8820}"
: "${SECRET_NAME:=edgewise-api-key}"
: "${ACME_EMAIL:=}"
: "${SWAP_MB:=1024}"
: "${RUNNER:=on}"
: "${RUNNER_PORT:=8840}"
: "${RUNNER_SECRET_NAME:=edgewise-claude-token}"
: "${RUNNER_ORIGINS:=}"
: "${IDLE_STOP_MIN:=0}"
: "${CLAUDE_CODE_VERSION:=2.1.340}"
: "${CLAUDE_CODE_METHOD:=npm}"
: "${RELATE_VERSION:=v1.5.0}"
: "${LIVE:=on}"
: "${LIVE_PORT:=8850}"
: "${LIVE_ORIGINS:=}"
: "${LIVE_WAIT_SECONDS:=90}"
[[ "$RUNNER" == on || "$RUNNER" == off ]] || { echo "RUNNER is on or off" >&2; exit 1; }
[[ "$LIVE" == on || "$LIVE" == off ]] || { echo "LIVE is on or off" >&2; exit 1; }
[[ "$LIVE_PORT" =~ ^[0-9]{4,5}$ ]] || { echo "LIVE_PORT is a port number" >&2; exit 1; }
# The extra origins go into the live service's command line as --origin flags, and into deploy.env, which
# idle stop reads: plain https origins and commas, nothing else (no spaces, no shell).
[[ "$LIVE_ORIGINS" =~ ^[A-Za-z0-9.:/,-]*$ ]] || { echo "LIVE_ORIGINS is a comma list of https://host origins" >&2; exit 1; }
live_origin_args=""
for origin in ${LIVE_ORIGINS//,/ }; do
  [[ "$origin" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$ ]] || { echo "LIVE_ORIGINS: '$origin' is not an https://host origin" >&2; exit 1; }
  live_origin_args+=" --origin $origin"
done

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ "$(id -u)" == 0 ]] || { echo "run as root (sudo)" >&2; exit 1; }

say() { printf '==> %s\n' "$*"; }
export DEBIAN_FRONTEND=noninteractive

# ---- packages ----------------------------------------------------------------------------------------
say "packages"
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  ca-certificates curl gnupg apt-transport-https debian-archive-keyring debian-keyring \
  python3.13 python3.13-venv unattended-upgrades logrotate util-linux openssh-client >/dev/null
if [[ "$RUNNER" == on && "$CLAUDE_CODE_METHOD" == npm ]]; then
  # Debian's own Node.js and npm, for the Claude Code npm package.
  apt-get install -y -qq --no-install-recommends nodejs npm >/dev/null
  say "node $(node --version)"
fi
if ! python3.13 --version >/dev/null 2>&1; then
  echo "python3.13 is not available from this image's package sources. Use a Debian 13 image (IMAGE_FAMILY=debian-13)." >&2
  exit 1
fi
say "python $(python3.13 --version | cut -d' ' -f2)"

# Security updates install themselves (Debian's default policy: security origin only).
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

# ---- Caddy (the project's own apt repository) ---------------------------------------------------------
if ! command -v caddy >/dev/null 2>&1; then
  say "caddy"
  curl -fsSL 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -fsSL 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' >/etc/apt/sources.list.d/caddy-stable.list
  apt-get update -qq
  apt-get install -y -qq caddy >/dev/null
fi

# ---- user and folders ---------------------------------------------------------------------------------
say "user and folders"
if ! id edgewise >/dev/null 2>&1; then
  useradd --system --home-dir /var/lib/edgewise --shell /usr/sbin/nologin --user-group edgewise
fi
install -d -m 0755 -o root -g root /opt/edgewise /opt/edgewise/releases /opt/edgewise/venvs
install -d -m 0750 -o root -g edgewise /var/lib/edgewise /var/lib/edgewise/stores
install -d -m 0750 -o edgewise -g edgewise /var/lib/edgewise/models
install -d -m 0700 -o root -g root /var/lib/edgewise/upload /var/cache/edgewise-pip
install -d -m 0750 -o root -g edgewise /etc/edgewise
install -d -m 0755 -o root -g root /var/log/edgewise
install -d -m 0755 /etc/caddy/routes.d
install -d -m 0750 -o caddy -g caddy /var/log/caddy
if [[ "$RUNNER" == on ]]; then
  # The runner's own user: it holds the sign-in token, which the public service must not be able to read.
  # The edgewise group lets it read the demo store and the embedding model.
  if ! id edgewise-runner >/dev/null 2>&1; then
    useradd --system --home-dir /var/lib/edgewise-runner --shell /usr/sbin/nologin --user-group \
      --groups edgewise edgewise-runner
  fi
  usermod -a -G edgewise edgewise-runner
  install -d -m 0700 -o edgewise-runner -g edgewise-runner /var/lib/edgewise-runner
fi
[[ -e /var/log/caddy/access.log ]] || install -m 0640 -o caddy -g caddy /dev/null /var/log/caddy/access.log

# What the release script needs to know about this machine, and the live service's extra origins, which
# idle stop reads (as data, never run) to count a visitor's Ask box.
cat >/etc/edgewise/deploy.env <<EOF
DOMAIN=${DOMAIN}
APP_PORT=${APP_PORT}
SECRET_NAME=${SECRET_NAME}
RUNNER_PORT=${RUNNER_PORT}
LIVE_PORT=${LIVE_PORT}
LIVE_ORIGINS=${LIVE_ORIGINS}
EOF
chmod 0644 /etc/edgewise/deploy.env

# ---- swap: a small buffer so a memory spike is a slowdown, not a kill --------------------------------
if [[ "$SWAP_MB" -gt 0 && ! -f /swapfile ]]; then
  say "swap ${SWAP_MB} MB"
  fallocate -l "${SWAP_MB}M" /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
  echo 'vm.swappiness=10' >/etc/sysctl.d/90-edgewise.conf
  sysctl -q -p /etc/sysctl.d/90-edgewise.conf || true
fi

# ---- memory limits: each service is capped below the whole machine, so one that leaks can never take the
# OS, Caddy, SSH or the other service with it. The public service measured 567 MB after a real find; one
# compare run is two Claude Code processes, Relate's MCP server and the brief's embedding model in the
# runner, about 1.5 GB by estimate (not yet measured on the VM: ./ops.sh status during the first live run
# shows it). The live service is estimated at 0.6 to 0.9 GB resident (the store and the embedding model);
# its cap is 15% of RAM, so the three caps together come to 100% with the runner on (35 + 50 + 15).
total_mb="$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo)"
if [[ "$RUNNER" == on ]]; then
  mem_max=$((total_mb * 35 / 100))
  runner_max=$((total_mb * 50 / 100))
else
  mem_max=$((total_mb * 55 / 100))
  runner_max=0
fi
if [[ "$LIVE" == on ]]; then live_max=$((total_mb * 15 / 100)); else live_max=0; fi
mem_high=$((mem_max * 85 / 100))
runner_high=$((runner_max * 85 / 100))
live_high=$((live_max * 85 / 100))
race_max=$((total_mb * 70 / 100))
race_high=$((race_max * 90 / 100))
say "memory: ${total_mb} MB total; service high ${mem_high} MB, max ${mem_max} MB"
if [[ "$RUNNER" == on ]]; then say "memory: compare runner high ${runner_high} MB, max ${runner_max} MB"; fi
if [[ "$LIVE" == on ]]; then say "memory: live service high ${live_high} MB, max ${live_max} MB"; fi

# ---- the service --------------------------------------------------------------------------------------
say "systemd units"
render() {
  sed \
    -e "s|@DOMAIN@|${DOMAIN}|g" \
    -e "s|@APP_PORT@|${APP_PORT}|g" \
    -e "s|@MEMORY_HIGH@|${mem_high}M|g" \
    -e "s|@MEMORY_MAX@|${mem_max}M|g" \
    -e "s|@RACE_MEMORY_HIGH@|${race_high}M|g" \
    -e "s|@RACE_MEMORY_MAX@|${race_max}M|g" \
    -e "s|@SECRET_NAME@|${SECRET_NAME}|g" \
    -e "s|@RUNNER_PORT@|${RUNNER_PORT}|g" \
    -e "s|@RUNNER_MEMORY_HIGH@|${runner_high}M|g" \
    -e "s|@RUNNER_MEMORY_MAX@|${runner_max}M|g" \
    -e "s|@RUNNER_SECRET_NAME@|${RUNNER_SECRET_NAME}|g" \
    -e "s|@LIVE_PORT@|${LIVE_PORT}|g" \
    -e "s|@LIVE_MEMORY_HIGH@|${live_high}M|g" \
    -e "s|@LIVE_MEMORY_MAX@|${live_max}M|g" \
    -e "s|@LIVE_ORIGIN_ARGS@|${live_origin_args}|g" \
    "$1"
}
render "$HERE/edgewise.service.tmpl" >/etc/systemd/system/edgewise.service
# The race slot is installed as an example only, never enabled.
install -d -m 0755 /usr/share/edgewise
render "$HERE/edgewise-race.service.example" >/usr/share/edgewise/edgewise-race.service.example
install -m 0644 "$HERE/race.caddy.example" /usr/share/edgewise/race.caddy.example

install -m 0755 "$HERE/edgewise-fetch-secret" /usr/local/sbin/edgewise-fetch-secret
render "$HERE/edgewise-healthcheck" >/usr/local/sbin/edgewise-healthcheck
chmod 0755 /usr/local/sbin/edgewise-healthcheck
install -m 0644 "$HERE/edgewise-healthcheck.service" /etc/systemd/system/edgewise-healthcheck.service
install -m 0644 "$HERE/edgewise-healthcheck.timer" /etc/systemd/system/edgewise-healthcheck.timer
install -m 0755 "$HERE/release.sh" /usr/local/sbin/edgewise-release

# Idle stop: installed always, on only when asked. The setting is kept on the VM (./ops.sh idle-stop), so a
# later provision does not undo it; only the first one takes IDLE_STOP_MIN.
install -m 0755 "$HERE/edgewise-idle-stop" /usr/local/sbin/edgewise-idle-stop
install -m 0644 "$HERE/edgewise-idle-stop.service" /etc/systemd/system/edgewise-idle-stop.service
install -m 0644 "$HERE/edgewise-idle-stop.timer" /etc/systemd/system/edgewise-idle-stop.timer
if [[ ! -f /etc/edgewise/idle-stop.conf ]]; then
  printf '# Minutes with no visitor before the VM stops itself. 0: never (the default). Change with ./ops.sh idle-stop.\nIDLE_MIN=%s\n' \
    "$IDLE_STOP_MIN" >/etc/edgewise/idle-stop.conf
  chmod 0644 /etc/edgewise/idle-stop.conf
fi

# The schedule (./ops.sh schedule): the clock both scripts use, the script, the go-live and stop-at
# services, and the boot unit. The timers and /etc/edgewise/schedule.conf are written by edgewise-schedule
# from the VM's metadata, never here, so a re-provision keeps whatever is set.
install -d -m 0755 /usr/local/lib/edgewise
install -m 0644 "$HERE/edgewise-clock.sh" /usr/local/lib/edgewise/clock.sh
install -m 0755 "$HERE/edgewise-schedule" /usr/local/sbin/edgewise-schedule
for unit in edgewise-go-live.service edgewise-stop-at.service edgewise-schedule-boot.service; do
  install -m 0644 "$HERE/$unit" "/etc/systemd/system/$unit"
done

# ---- the compare runner -----------------------------------------------------------------------------------
if [[ "$RUNNER" == on ]]; then
  say "compare runner: Relate ${RELATE_VERSION}"
  RELATE_VERSION="$RELATE_VERSION" bash "$HERE/install-relate.sh"
  say "compare runner: Claude Code ${CLAUDE_CODE_VERSION} (${CLAUDE_CODE_METHOD})"
  CLAUDE_CODE_VERSION="$CLAUDE_CODE_VERSION" CLAUDE_CODE_METHOD="$CLAUDE_CODE_METHOD" bash "$HERE/install-claude-code.sh"
  render "$HERE/edgewise-runner.service.tmpl" >/etc/systemd/system/edgewise-runner.service
  # Its settings (src/edgewise/runner/config.py). Nothing secret: the token comes from Secret Manager.
  cat >/etc/edgewise/runner.env <<EOF
# Written by vm/provision.sh; changes by hand go in runner.local.env (./ops.sh runner set NAME=VALUE).
EDGEWISE_RUNNER_HOST=127.0.0.1
EDGEWISE_RUNNER_PORT=${RUNNER_PORT}
EDGEWISE_RUNNER_CLAUDE=/opt/claude-code/bin/claude
EDGEWISE_RUNNER_RELATE=/opt/relate/bin/relate
EDGEWISE_RUNNER_STORE=/var/lib/edgewise/stores/demo.rl
EDGEWISE_RUNNER_MODEL_CACHE=/var/lib/edgewise/models
EDGEWISE_RUNNER_STATE_DIR=/var/lib/edgewise-runner
EDGEWISE_RUNNER_TRUSTED_PROXIES=1
EDGEWISE_RUNNER_ALLOWED_ORIGINS=${RUNNER_ORIGINS}
EOF
  chmod 0644 /etc/edgewise/runner.env
  install -m 0755 "$HERE/edgewise-runner-ctl" /usr/local/sbin/edgewise-runner-ctl
  render "$HERE/runner.caddy" >/etc/caddy/routes.d/20-runner.caddy
  chmod 0644 /etc/caddy/routes.d/20-runner.caddy
else
  # Off: no route to it, and nothing running. Its user and folders stay, for turning it back on.
  rm -f /etc/caddy/routes.d/20-runner.caddy
  if [[ -f /etc/systemd/system/edgewise-runner.service ]]; then
    systemctl disable --now edgewise-runner.service >/dev/null 2>&1 || true
  fi
fi

# ---- the live service -------------------------------------------------------------------------------------
# Its unit, enabled for boot. Like the public service it starts for real at the first ./update.sh, which
# gives it code and a store, and a release restarts it and waits for it (vm/release.sh). Once a release
# exists, a provision restarts it so a change to its unit goes live.
# Whether it stays on is decided by the release's files, never by a clock. The release on the VM either has
# the live service's code (src/edgewise/runner/live.py, which came in the same change as its "live" command)
# or it does not:
#   - it has it: the unit stays on and the route goes in, however long the service takes to load. The wait
#     below only reports. A slow start is not a failure: the health timer gives it LIVE_WARM_SECONDS (300 s,
#     vm/edgewise-healthcheck) from its start, then restarts it after three misses in a row;
#   - it does not (a release from before the live service): the unit is turned off and the route goes, so
#     the public MCP links stay on the relay and the next release does not wait for a service it lacks.
LIVE_CODE=/opt/edgewise/current/app/src/edgewise/runner/live.py
live_ready() {
  curl -fsS -m 3 -H "Host: ${DOMAIN}" "http://127.0.0.1:${LIVE_PORT}/api/live/health" 2>/dev/null | grep -Eq '"ready": *true'
}
if [[ "$LIVE" == on ]]; then
  say "live service: port ${LIVE_PORT}, state in /var/lib/edgewise-live"
  render "$HERE/edgewise-live.service.tmpl" >/etc/systemd/system/edgewise-live.service
  chmod 0644 /etc/systemd/system/edgewise-live.service
  systemctl daemon-reload
  if [[ -e /opt/edgewise/current && ! -f "$LIVE_CODE" ]]; then
    rm -f /etc/caddy/routes.d/10-live.caddy
    systemctl disable --now edgewise-live.service >/dev/null 2>&1 || true
    say "live service: OFF. The release on the VM ($(readlink /opt/edgewise/current)) has no live service code"
    say "  (no app/src/edgewise/runner/live.py), so its unit is off and its route too; /mcp/* stays on the relay."
    say "  Ship code that has it (./update.sh), then run ./provision.sh again."
  else
    systemctl enable edgewise-live.service >/dev/null 2>&1
    render "$HERE/live.caddy" >/etc/caddy/routes.d/10-live.caddy
    chmod 0644 /etc/caddy/routes.d/10-live.caddy
    say "live service: route on; /api/brief*, /api/fence*, /api/live/* and /mcp/* go to it"
    if [[ -e /opt/edgewise/current ]]; then
      systemctl restart edgewise-live.service || true
      live_from=$SECONDS
      until live_ready || ((SECONDS - live_from >= LIVE_WAIT_SECONDS)); do sleep 1; done
      if live_ready; then
        say "live service: ready (\"ready\": true) after about $((SECONDS - live_from))s"
      else
        say "live service: still loading after ${LIVE_WAIT_SECONDS}s (the store and the embedding model), or failing. The"
        say "  release has its code, so its unit stays on and its route too. Until it is ready, its routes answer 502"
        say "  or 503 \"warming\". The health timer gives it 300 s from its start, then restarts it after three misses"
        say "  in a row. Watch it: ./ops.sh status (\"ready\": true) and ./ops.sh logs live, which says which."
      fi
    else
      say "live service: no release yet; the first ./update.sh starts it and waits for it"
    fi
  fi
else
  # Off: no route to it (the relay serves /mcp/* again), and nothing running. Its state folder stays.
  rm -f /etc/caddy/routes.d/10-live.caddy
  if [[ -f /etc/systemd/system/edgewise-live.service ]]; then
    systemctl disable --now edgewise-live.service >/dev/null 2>&1 || true
  fi
fi

# ---- Caddy config -------------------------------------------------------------------------------------
say "caddy config for ${DOMAIN}"
if [[ -n "$ACME_EMAIL" ]]; then
  email_line=$'\temail '"$ACME_EMAIL"$'\n'
else
  email_line=''
fi
if [[ ! -e /etc/caddy/routes.d/00-readme.caddy ]]; then
  cat >/etc/caddy/routes.d/00-readme.caddy <<'EOF'
# Routes for the race server go in this folder (see /usr/share/edgewise/race.caddy.example).
# This file only makes sure the import below always has something to match.
EOF
fi
tmp_caddy="$(mktemp)"
render "$HERE/Caddyfile.tmpl" | python3.13 -c '
import sys
text = sys.stdin.read()
sys.stdout.write(text.replace("@ACME_EMAIL_LINE@", sys.argv[1]))' "$email_line" >"$tmp_caddy"
install -m 0644 "$tmp_caddy" /etc/caddy/Caddyfile
rm -f "$tmp_caddy"
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null

# ---- logs ---------------------------------------------------------------------------------------------
say "log limits"
install -d /etc/systemd/journald.conf.d
cat >/etc/systemd/journald.conf.d/edgewise.conf <<'EOF'
[Journal]
SystemMaxUse=300M
MaxRetentionSec=14day
EOF
cat >/etc/logrotate.d/edgewise <<'EOF'
/var/log/edgewise/*.log {
    weekly
    rotate 8
    compress
    delaycompress
    missingok
    notifempty
    create 0640 root adm
}
EOF
systemctl restart systemd-journald

# ---- start --------------------------------------------------------------------------------------------
systemctl daemon-reload
systemctl enable caddy.service edgewise.service edgewise-healthcheck.timer >/dev/null 2>&1
systemctl enable --now edgewise-healthcheck.timer
systemctl reload-or-restart caddy.service
# edgewise.service starts for real at the first ./update.sh, which gives it code and a store. Until then
# it must not crash-loop, so it is enabled for boot but not started here. The runner likewise; once a
# release exists, a provision restarts it so a change to its unit or settings goes live.
if [[ "$RUNNER" == on ]]; then
  systemctl enable edgewise-runner.service >/dev/null 2>&1
  if [[ -e /opt/edgewise/current ]]; then systemctl restart edgewise-runner.service; fi
fi
# The schedule first: past a go-live it sets IDLE_MIN=0, which the idle stop step below then reads.
systemctl enable edgewise-schedule-boot.service >/dev/null 2>&1
if /usr/local/sbin/edgewise-schedule sync; then
  say "schedule: $(grep -E '^(GO_LIVE_AT|STOP_AT)=' /etc/edgewise/schedule.conf 2>/dev/null | tr '\n' ' ')"
else
  say "schedule: could not be read now; the VM takes it at its next boot (./ops.sh schedule status)"
fi
idle_min="$(grep -E '^IDLE_MIN=[0-9]+$' /etc/edgewise/idle-stop.conf | tail -n 1 | cut -d= -f2 || true)"
if [[ "${idle_min:-0}" =~ ^[0-9]+$ ]] && ((${idle_min:-0} >= 5)); then
  systemctl enable --now edgewise-idle-stop.timer >/dev/null 2>&1
  say "idle stop: ON, the VM stops after ${idle_min} minutes with no visitor"
else
  systemctl disable --now edgewise-idle-stop.timer >/dev/null 2>&1 || true
  say "idle stop: off (the VM stays on until ./ops.sh stop)"
fi

say "done"
cat <<EOF

The machine is ready: Python $(python3.13 --version | cut -d' ' -f2), Caddy $(caddy version | cut -d' ' -f1), the service enabled, nothing running yet.
Compare runner: ${RUNNER}$([[ "$RUNNER" == on ]] && printf ' (Claude Code %s, Relate %s, port %s); it goes live once it has code, a store and the sign-in token' "$CLAUDE_CODE_VERSION" "$RELATE_VERSION" "$RUNNER_PORT").
Live service: ${LIVE}$([[ "$LIVE" == on ]] && printf ' (port %s, route %s)' "$LIVE_PORT" "$([[ -e /etc/caddy/routes.d/10-live.caddy ]] && echo on || echo 'off: the release on the VM has no live service code')").
Next, from the laptop:  ./update.sh --store demo=<path to the demo store>
EOF
