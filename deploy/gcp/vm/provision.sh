#!/usr/bin/env bash
# Runs ON THE VM, as root, once (and again whenever this folder changes: every step is idempotent).
# Started from the laptop by deploy/gcp/provision.sh, which copies this folder over first.
#
#   DOMAIN=edgewise.manideep.info ACME_EMAIL= APP_PORT=8820 SECRET_NAME=edgewise-api-key \
#     bash provision.sh
#
# What it sets up: Python 3.13, a dedicated user, the folder layout, a small swap file, the systemd
# service (restart, memory limits, sandbox), Caddy with automatic HTTPS, a health timer, log limits,
# automatic security updates, and the (disabled) slot for the race server.
# It installs no application code: ./update.sh does that, so this step never needs a store.

set -Eeuo pipefail

: "${DOMAIN:?DOMAIN is required}"
: "${APP_PORT:=8820}"
: "${SECRET_NAME:=edgewise-api-key}"
: "${ACME_EMAIL:=}"
: "${SWAP_MB:=1024}"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[[ "$(id -u)" == 0 ]] || { echo "run as root (sudo)" >&2; exit 1; }

say() { printf '==> %s\n' "$*"; }
export DEBIAN_FRONTEND=noninteractive

# ---- packages ----------------------------------------------------------------------------------------
say "packages"
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  ca-certificates curl gnupg apt-transport-https debian-archive-keyring debian-keyring \
  python3.13 python3.13-venv unattended-upgrades logrotate util-linux >/dev/null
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
[[ -e /var/log/caddy/access.log ]] || install -m 0640 -o caddy -g caddy /dev/null /var/log/caddy/access.log

# What the release script needs to know about this machine.
cat >/etc/edgewise/deploy.env <<EOF
DOMAIN=${DOMAIN}
APP_PORT=${APP_PORT}
SECRET_NAME=${SECRET_NAME}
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

# ---- memory limits: about half of RAM for the public service, the rest for the OS, Caddy, the race slot
total_mb="$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo)"
mem_max=$((total_mb * 55 / 100))
mem_high=$((mem_max * 85 / 100))
race_max=$((total_mb * 70 / 100))
race_high=$((race_max * 90 / 100))
say "memory: ${total_mb} MB total; service high ${mem_high} MB, max ${mem_max} MB"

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
# it must not crash-loop, so it is enabled for boot but not started here.

say "done"
cat <<EOF

The machine is ready: Python $(python3.13 --version | cut -d' ' -f2), Caddy $(caddy version | cut -d' ' -f1), the service enabled, nothing running yet.
Next, from the laptop:  ./update.sh --store demo=<path to the demo store>
EOF
