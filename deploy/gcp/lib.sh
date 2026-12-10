#!/usr/bin/env bash
# Shared settings and helpers for the scripts in deploy/gcp. Source it, do not run it.
#
# Every setting has a default below and can be changed three ways, in this order of strength:
#   1. the environment            MACHINE_TYPE=e2-medium ./create.sh
#   2. deploy/gcp/local.env       (git-ignored; copy config.env.example)
#   3. the defaults in this file
#
# Safety rules this file enforces for every script:
#   - gcloud always talks to $PROJECT_ID (CLOUDSDK_CORE_PROJECT is exported), never to whatever project
#     the laptop's gcloud happens to have as its default.
#   - DRY_RUN=1 prints every command that would change something and runs none of them.
#   - nothing here ever prints a secret: secrets are read from a hidden prompt straight into gcloud.

# shellcheck shell=bash

if [[ -n "${EDGEWISE_LIB_LOADED:-}" ]]; then return 0; fi
EDGEWISE_LIB_LOADED=1

GCP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Exported: the scripts that source this file use them.
export REPO_ROOT
REPO_ROOT="$(cd "$GCP_DIR/../.." && pwd)"

# Values given in the environment win over local.env, which wins over the defaults. Remember the
# variables that are already set, load local.env, then put the remembered ones back. (No bash 4 features:
# the Mac's /bin/bash is 3.2.)
_settings="PROJECT_ID PROJECT_NAME REGION ZONE DOMAIN ACME_EMAIL BILLING_ACCOUNT BUDGET_USD MACHINE_TYPE
  DISK_GB DISK_TYPE IMAGE_FAMILY IMAGE_PROJECT VM_NAME ADDRESS_NAME NETWORK_NAME SUBNET_NAME SUBNET_RANGE
  VM_SA_NAME SECRET_NAME SSH_MODE SSH_SOURCE_RANGES ORG_ID FOLDER_ID APP_PORT SWAP_MB
  RUNNER RUNNER_PORT RUNNER_SECRET_NAME RUNNER_ORIGINS IDLE_STOP_MIN CLAUDE_CODE_VERSION CLAUDE_CODE_METHOD
  RELATE_VERSION GO_LIVE_AT STOP_AT VM_DAY_USD VM_STOPPED_DAY_USD SPEND_CAP_USD LIVE LIVE_PORT LIVE_ORIGINS
  ALERT_EMAIL SITE_DOMAIN"
for _v in $_settings; do
  if [[ -n "${!_v+x}" ]]; then
    printf -v "_keep_$_v" '%s' "${!_v}"
    printf -v "_kept_$_v" '%s' 1
  fi
done
if [[ -f "$GCP_DIR/local.env" ]]; then
  # shellcheck disable=SC1091
  source "$GCP_DIR/local.env"
fi
for _v in $_settings; do
  _kept="_kept_$_v"
  if [[ -n "${!_kept+x}" ]]; then
    _keep="_keep_$_v"
    printf -v "$_v" '%s' "${!_keep}"
  fi
done
unset _v _kept _keep _settings

# ---- the decisions (Mani, Dec 3) -------------------------------------------------------------------
: "${PROJECT_ID:=edgewise-demo}"           # a new project; project ids are global, so a taken id needs a suffix
: "${PROJECT_NAME:=Edgewise demo}"
: "${REGION:=us-central1}"                  # Iowa
: "${ZONE:=${REGION}-f}"
: "${DOMAIN:=edgewise-api.manideep.info}"   # the VM's name. The site itself is on Firebase, at edgewise.manideep.info
: "${ACME_EMAIL:=}"                         # optional: Let's Encrypt expiry notices go here
: "${BILLING_ACCOUNT:=}"                    # Mani chooses it at create time; never guessed
: "${BUDGET_USD:=30}"
# ---- the machine (Mani, Dec 9: "let's keep the small VM", on for the whole judging period) -----------
# e2-standard-2 is 2 vCPU and 8 GB: the public service, plus the compare runner's two Claude Code sessions
# and Relate's MCP server at once. About $1.83 a day with its disk and IP (README, section 3).
: "${MACHINE_TYPE:=e2-standard-2}"
: "${DISK_GB:=30}"
: "${DISK_TYPE:=pd-balanced}"
: "${IMAGE_FAMILY:=debian-13}"              # Debian 13 ships Python 3.13
: "${IMAGE_PROJECT:=debian-cloud}"
: "${VM_NAME:=edgewise}"
: "${ADDRESS_NAME:=edgewise-ip}"
: "${NETWORK_NAME:=edgewise-net}"
: "${SUBNET_NAME:=edgewise-${REGION}}"
: "${SUBNET_RANGE:=10.20.0.0/24}"
: "${VM_SA_NAME:=edgewise-vm}"
: "${SECRET_NAME:=edgewise-api-key}"
: "${SSH_MODE:=iap}"                        # iap: SSH only through Google's tunnel; open: port 22 from anywhere
: "${SSH_SOURCE_RANGES:=}"                  # overrides the range the SSH firewall rule allows
: "${ORG_ID:=}"
: "${FOLDER_ID:=}"
: "${APP_PORT:=8820}"                       # the relay's own port, loopback only
: "${SWAP_MB:=1024}"
# ---- the compare runner (src/edgewise/runner): the site's Compare and "Same question without Edgewise" --
: "${RUNNER:=on}"                           # on: install and run it beside the public service; off: neither
: "${RUNNER_PORT:=8840}"                    # its own port, loopback only; Caddy sends /api/compare/* there
: "${RUNNER_SECRET_NAME:=edgewise-claude-token}"   # Claude Code's sign-in token (claude setup-token)
: "${RUNNER_ORIGINS:=}"                     # pages allowed besides https://edgewise-relate.web.app, comma list
: "${IDLE_STOP_MIN:=0}"                     # 0: never stops by itself. N: the VM stops after N idle minutes
: "${CLAUDE_CODE_VERSION:=2.1.340}"         # pinned: the version the runner's flags were checked against
: "${CLAUDE_CODE_METHOD:=npm}"              # npm: Node from Debian + the npm package. native: Anthropic's installer
: "${RELATE_VERSION:=v1.6.0}"               # the open side's server: the version of relate-db (1.5.0 cannot open its stores)
# ---- the live service (python -m edgewise.runner live): the Ask box's briefs, the fence counts, the MCP link --
: "${LIVE:=on}"                             # on: install and run it; Caddy sends it /api/brief*, /api/fence*, /mcp/*
: "${LIVE_PORT:=8850}"                      # its own port, loopback only
: "${LIVE_ORIGINS:=}"                       # pages allowed besides the ones the service knows already, comma list
: "${ALERT_EMAIL:=}"                        # ./ops.sh uptime set: where the alert email goes when --email is not given
: "${SITE_DOMAIN:=edgewise.manideep.info}"  # the site on Firebase: ./ops.sh uptime set checks its page too
# ---- the schedule (Mani, Dec 9): idle stop until submission, then 24/7, then a stop at the budget ---------
# Both are UTC, ISO 8601 (2026-12-12T02:00:00Z). They are what ./ops.sh schedule set takes when it is given
# no flag; the VM keeps the ones set (in its metadata and /etc/edgewise/schedule.conf), not these.
: "${GO_LIVE_AT:=}"                         # from then on idle stop is off for good: the VM stays on 24/7
: "${STOP_AT:=}"                            # then the VM powers off: disk and IP kept, compute billing stops
# The README's figures (section 3), for the cost line of ./ops.sh schedule. Not read from Google.
: "${VM_DAY_USD:=1.83}"                     # a day on: e2-standard-2, its 30 GB disk and the IP
: "${VM_STOPPED_DAY_USD:=0.22}"             # a day stopped: the disk and the IP only ($6.65 a month)
: "${SPEND_CAP_USD:=13}"                    # Mani's cap for the VM: $10 (Dec 4), about $13 to stay on through Dec 17 (Dec 9)

# UTC times, the same code the VM runs (vm/edgewise-clock.sh): clock_parse, clock_iso, clock_in, clock_now.
# shellcheck source-path=SCRIPTDIR
# shellcheck source=vm/edgewise-clock.sh
source "$GCP_DIR/vm/edgewise-clock.sh"

export IAP_RANGE="35.235.240.0/20"          # Google's IAP TCP forwarding range
export VM_SA_EMAIL="${VM_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
DRY_RUN="${DRY_RUN:-0}"

# The runner settings travel to the VM on a command line and into files there: hold them to plain values.
check_runner_settings() {
  [[ "$RUNNER" == on || "$RUNNER" == off ]] || die "RUNNER is on or off, not $RUNNER"
  [[ "$RUNNER_PORT" =~ ^[0-9]{4,5}$ && "$RUNNER_PORT" != "$APP_PORT" ]] ||
    die "RUNNER_PORT must be a port number other than APP_PORT ($APP_PORT)"
  [[ "$RUNNER_SECRET_NAME" =~ ^[A-Za-z0-9_-]{1,255}$ ]] || die "RUNNER_SECRET_NAME is not a secret name"
  if ! [[ "$IDLE_STOP_MIN" =~ ^[0-9]+$ ]] || { [[ "$IDLE_STOP_MIN" != 0 ]] && ((IDLE_STOP_MIN < 5)); }; then
    die "IDLE_STOP_MIN is 0 (off) or a number of minutes, at least 5"
  fi
  [[ "$CLAUDE_CODE_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "CLAUDE_CODE_VERSION is a version like 2.1.340"
  [[ "$CLAUDE_CODE_METHOD" == npm || "$CLAUDE_CODE_METHOD" == native ]] || die "CLAUDE_CODE_METHOD is npm or native"
  [[ "$RELATE_VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "RELATE_VERSION is a version like v1.6.0"
  local t
  for t in GO_LIVE_AT STOP_AT; do
    [[ -z "${!t}" ]] || clock_parse "${!t}" >/dev/null || die "$t is a UTC time like 2026-12-12T02:00:00Z, not '${!t}'"
  done
  for t in VM_DAY_USD VM_STOPPED_DAY_USD SPEND_CAP_USD; do
    [[ "${!t}" =~ ^[0-9]+(\.[0-9]+)?$ ]] || die "$t is an amount in dollars like 1.83, not '${!t}'"
  done
  [[ "$LIVE" == on || "$LIVE" == off ]] || die "LIVE is on or off, not $LIVE"
  [[ "$LIVE_PORT" =~ ^[0-9]{4,5}$ && "$LIVE_PORT" != "$APP_PORT" && "$LIVE_PORT" != "$RUNNER_PORT" ]] ||
    die "LIVE_PORT must be a port number other than APP_PORT ($APP_PORT) and RUNNER_PORT ($RUNNER_PORT)"
  [[ -z "$ALERT_EMAIL" ]] || check_email ALERT_EMAIL "$ALERT_EMAIL"
  [[ "$SITE_DOMAIN" =~ ^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$ ]] || die "SITE_DOMAIN is a host name like edgewise.example.com, not '$SITE_DOMAIN'"
  check_origins RUNNER_ORIGINS
  check_origins LIVE_ORIGINS
}

# check_origins <NAME>: the setting is empty or a comma list of https://host[:port] origins with no path.
check_origins() {
  local origin rest="${!1}"
  while [[ -n "$rest" ]]; do
    origin="${rest%%,*}"
    [[ "$rest" == *,* ]] && rest="${rest#*,}" || rest=""
    [[ "$origin" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$ ]] ||
      die "$1 is a comma list of https://host origins with no path, not '$origin'"
  done
}

# check_email <what> <address>: one plain address. It goes into a gcloud flag, so no commas, spaces or quotes.
check_email() {
  [[ "$2" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$ ]] ||
    die "$1 is one email address like you@example.com, not '$2'"
}
ASSUME_YES="${ASSUME_YES:-0}"

export CLOUDSDK_CORE_PROJECT="$PROJECT_ID"
export CLOUDSDK_CORE_DISABLE_PROMPTS=1
export CLOUDSDK_COMPUTE_ZONE="$ZONE"
export CLOUDSDK_COMPUTE_REGION="$REGION"

# ---- output -----------------------------------------------------------------------------------------
if [[ -t 2 ]]; then _b=$'\033[1m'; _g=$'\033[32m'; _y=$'\033[33m'; _r=$'\033[31m'; _0=$'\033[0m'; else _b=; _g=; _y=; _r=; _0=; fi
step() { printf '\n%s== %s%s\n' "$_b" "$*" "$_0" >&2; }
ok() { printf '  %sok%s    %s\n' "$_g" "$_0" "$*" >&2; }
skip() { printf '  %sskip%s  %s\n' "$_y" "$_0" "$*" >&2; }
info() { printf '        %s\n' "$*" >&2; }
warn() { printf '  %swarn%s  %s\n' "$_y" "$_0" "$*" >&2; }
die() { printf '\n%serror%s %s\n' "$_r" "$_0" "$*" >&2; exit 1; }

# ---- running commands -------------------------------------------------------------------------------
# run: a command that changes something. Dry runs print it and stop there.
run() {
  if [[ "$DRY_RUN" == 1 ]]; then
    printf '  [dry-run] %s\n' "$(printf '%q ' "$@")" >&2
    return 0
  fi
  "$@"
}

# probe: a read-only command whose exit status answers a question. Dry runs answer "no" without calling
# anything, so a dry run is a plan of everything from scratch and never touches the account.
probe() {
  if [[ "$DRY_RUN" == 1 ]]; then return 1; fi
  "$@" >/dev/null 2>&1
}

# capture: a read-only command whose output is wanted. Dry runs return nothing.
capture() {
  if [[ "$DRY_RUN" == 1 ]]; then return 0; fi
  "$@" 2>/dev/null || true
}

confirm() {
  local prompt="$1"
  if [[ "$ASSUME_YES" == 1 || "$DRY_RUN" == 1 ]]; then return 0; fi
  if [[ ! -t 0 ]]; then die "$prompt needs a yes, and there is no terminal. Pass --yes to answer it."; fi
  local answer
  read -r -p "$prompt [y/N] " answer
  [[ "$answer" == y || "$answer" == Y || "$answer" == yes ]]
}

need_tool() { command -v "$1" >/dev/null 2>&1 || die "$1 is not installed. $2"; }

require_gcloud() {
  need_tool gcloud "Install the Google Cloud CLI: https://cloud.google.com/sdk/docs/install"
}

# Who gcloud is logged in as; empty when nobody is. Logging in is Mani's step (gcloud auth login).
active_account() {
  gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null | head -n 1
}

require_login() {
  require_gcloud
  ACCOUNT="$(active_account)"
  if [[ -z "$ACCOUNT" ]]; then
    die "gcloud is not logged in. This step is Mani's: run  gcloud auth login  in a terminal, then try again."
  fi
  export ACCOUNT
}

# ---- ssh --------------------------------------------------------------------------------------------
# SSH_FLAGS is the flag list every `gcloud compute ssh` and `scp` call shares.
build_ssh_flags() {
  SSH_FLAGS=(--project "$PROJECT_ID" --zone "$ZONE")
  if [[ "$SSH_MODE" == iap ]]; then SSH_FLAGS+=(--tunnel-through-iap); fi
}

# vm_ssh <remote command...>: run a command on the VM (joined into one string for the remote shell).
vm_ssh() {
  build_ssh_flags
  gcloud compute ssh "$VM_NAME" "${SSH_FLAGS[@]}" --quiet --command "$*"
}

# vm_scp <local paths...> <remote dir>: copy files to the VM.
vm_scp() {
  build_ssh_flags
  local dest="${*: -1}"
  local srcs=("${@:1:$#-1}")
  gcloud compute scp "${SSH_FLAGS[@]}" --quiet "${srcs[@]}" "$VM_NAME:$dest"
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi
}
