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
REPO_ROOT="$(cd "$GCP_DIR/../.." && pwd)"

# Values given in the environment win over local.env, which wins over the defaults. Remember the
# variables that are already set, load local.env, then put the remembered ones back. (No bash 4 features:
# the Mac's /bin/bash is 3.2.)
_settings="PROJECT_ID PROJECT_NAME REGION ZONE DOMAIN ACME_EMAIL BILLING_ACCOUNT BUDGET_USD MACHINE_TYPE
  DISK_GB DISK_TYPE IMAGE_FAMILY IMAGE_PROJECT VM_NAME ADDRESS_NAME NETWORK_NAME SUBNET_NAME SUBNET_RANGE
  VM_SA_NAME SECRET_NAME SSH_MODE SSH_SOURCE_RANGES ORG_ID FOLDER_ID APP_PORT SWAP_MB"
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
: "${ZONE:=${REGION}-a}"
: "${DOMAIN:=edgewise.manideep.info}"
: "${ACME_EMAIL:=}"                         # optional: Let's Encrypt expiry notices go here
: "${BILLING_ACCOUNT:=}"                    # Mani chooses it at create time; never guessed
: "${BUDGET_USD:=30}"
# ---- the machine ----------------------------------------------------------------------------------
# e2-small is 2 GB and keeps the month under the cap; e2-medium is 4 GB and does not (see README, cost).
: "${MACHINE_TYPE:=e2-small}"
: "${DISK_GB:=20}"
: "${DISK_TYPE:=pd-ssd}"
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

IAP_RANGE="35.235.240.0/20"                 # Google's IAP TCP forwarding range
VM_SA_EMAIL="${VM_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
DRY_RUN="${DRY_RUN:-0}"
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
