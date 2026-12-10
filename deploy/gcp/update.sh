#!/usr/bin/env bash
# update.sh: put new code and/or a new store on the VM, switch to it atomically, restart, check, and
# go back by itself if the check fails.
#
#   ./update.sh --store demo=PATH            code of HEAD + this store as the public site's store
#   ./update.sh                              code of HEAD only (the stores stay as they are)
#   ./update.sh --stores-only --store million=PATH
#   ./update.sh --ref some-branch-or-tag     code of another commit
#   ./update.sh --rollback                   the code goes back to the release before this one
#   ./update.sh --rollback --rollback-store demo     and the demo store goes back to its previous file
#   ./update.sh --dry-run ...                show what would be sent and run, change nothing
#
# Store names: "demo" is the store the public site serves. "million" is the 1M store for the race slot.
# Any other lowercase name is stored the same way and just waits there.
#
# What is sent is the COMMITTED tree (git archive of --ref, default HEAD), never the working folder, so
# what runs on the VM is exactly a commit. Stores are checksummed here and again there. Nothing secret is
# in what is sent: the race's API key and the compare runner's sign-in token live in Secret Manager
# (./ops.sh secret, ./ops.sh claude-token). The compare runner runs the same release: it restarts with it.

set -Eeuo pipefail
# shellcheck source-path=SCRIPTDIR
# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

REF=HEAD
STORES_ONLY=0
ROLLBACK=0
STORE_ARGS=()
ROLLBACK_STORES=()
CHECK_PUBLIC=1

while [[ $# -gt 0 ]]; do
  case "$1" in
    --store) STORE_ARGS+=("${2:?--store needs NAME=PATH}"); shift 2 ;;
    --stores-only) STORES_ONLY=1; shift ;;
    --ref) REF="${2:?--ref needs a git ref}"; shift 2 ;;
    --rollback) ROLLBACK=1; shift ;;
    --rollback-store) ROLLBACK_STORES+=("${2:?--rollback-store needs a name}"); shift 2 ;;
    --no-public-check) CHECK_PUBLIC=0; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h | --help) sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option $1 (try --help)" ;;
  esac
done

if [[ "$DRY_RUN" != 1 ]]; then require_login; fi

# ---- rollback ----------------------------------------------------------------------------------------
if [[ "$ROLLBACK" == 1 ]]; then
  step "Roll back on $VM_NAME"
  remote="sudo bash /usr/local/sbin/edgewise-release --rollback"
  for name in ${ROLLBACK_STORES[@]+"${ROLLBACK_STORES[@]}"}; do
    [[ "$name" =~ ^[a-z][a-z0-9-]{1,31}$ ]] || die "bad store name $name"
    remote+=" --rollback-store $name"
  done
  if [[ "$DRY_RUN" == 1 ]]; then info "[dry-run] ssh: $remote"; exit 0; fi
  vm_ssh "$remote"
  ok "rolled back"
  exit 0
fi

# ---- what to send ------------------------------------------------------------------------------------
if [[ "$STORES_ONLY" == 0 ]]; then
  need_tool git "Install git."
  git -C "$REPO_ROOT" rev-parse --verify --quiet "$REF^{commit}" >/dev/null || die "$REF is not a commit in this repository"
  short="$(git -C "$REPO_ROOT" rev-parse --short=9 "$REF^{commit}")"
  RELEASE_ID="$(date -u +%Y%m%dT%H%M%SZ)-$short"
  if [[ -n "$(git -C "$REPO_ROOT" status --porcelain --untracked-files=no)" ]]; then
    warn "the working folder has uncommitted changes; they are NOT sent (only the commit $short is)"
  fi
else
  RELEASE_ID="stores-$(date -u +%Y%m%dT%H%M%SZ)"
  short=""
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# The files the public service reads at run time. Nothing from bench/, no question sets, no stores.
SOURCE_PATHS=(src scopes pyproject.toml LICENSE edgewise.schema.toml pawl.schema.toml world-v2.schema.toml deploy/gcp/demo-links.toml)

TARBALL="" TARBALL_SHA=""
if [[ "$STORES_ONLY" == 0 ]]; then
  step "Package commit $short"
  TARBALL="$work/edgewise-$RELEASE_ID.tar.gz"
  git -C "$REPO_ROOT" archive --format=tar.gz -o "$TARBALL" "$REF" -- "${SOURCE_PATHS[@]}"
  TARBALL_SHA="$(sha256_of "$TARBALL")"
  info "$(du -h "$TARBALL" | cut -f1), sha256 ${TARBALL_SHA:0:12}"
fi

# ---- the stores ----------------------------------------------------------------------------------------
STORE_FILES=() STORE_SHAS=() STORE_NAMES=()
for spec in ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}; do
  name="${spec%%=*}"; path="${spec#*=}"
  [[ "$spec" == *=* ]] || die "--store wants NAME=PATH, got $spec"
  [[ "$name" =~ ^[a-z][a-z0-9-]{1,31}$ ]] || die "store name '$name' must be lowercase letters, digits and hyphens"
  [[ -f "$path" ]] || die "no store file at $path"
  step "Store $name"
  sha="$(sha256_of "$path")"
  info "$(du -h "$path" | cut -f1), sha256 ${sha:0:12}"
  STORE_NAMES+=("$name"); STORE_FILES+=("$path"); STORE_SHAS+=("$sha")
done
if [[ "$STORES_ONLY" == 1 && ${#STORE_NAMES[@]} -eq 0 ]]; then die "--stores-only needs at least one --store NAME=PATH"; fi

# ---- send and run --------------------------------------------------------------------------------------
remote_rel="edgewise-upload/$RELEASE_ID"      # relative to the login user's home on the VM

step "Send to $VM_NAME"
if [[ "$DRY_RUN" == 1 ]]; then
  info "[dry-run] would send vm/release.sh${TARBALL:+, the tarball}$(for n in ${STORE_NAMES[@]+"${STORE_NAMES[@]}"}; do printf ', store %s' "$n"; done)"
  info "[dry-run] would run on the VM: sudo bash release.sh (release $RELEASE_ID)"
  exit 0
fi

home_dir="$(vm_ssh "printf %s \"\$HOME\"" | tail -n 1)"
[[ "$home_dir" == /* ]] || die "could not find the login user's home on the VM (got '$home_dir')"
remote_dir="$home_dir/$remote_rel"
vm_ssh "umask 077; mkdir -p '$remote_dir'"

vm_scp "$GCP_DIR/vm/release.sh" "$remote_rel/release.sh"
release_args=()
if [[ "$STORES_ONLY" == 1 ]]; then
  release_args+=(--stores-only)
else
  vm_scp "$TARBALL" "$remote_rel/source.tar.gz"
  release_args+=(--id "$RELEASE_ID" --tarball "$remote_dir/source.tar.gz" --tarball-sha "$TARBALL_SHA")
fi
i=0
for name in ${STORE_NAMES[@]+"${STORE_NAMES[@]}"}; do
  info "sending the $name store (this is the slow step)"
  vm_scp "${STORE_FILES[$i]}" "$remote_rel/store-$name.rl"
  release_args+=(--store "$name=$remote_dir/store-$name.rl:${STORE_SHAS[$i]}")
  i=$((i + 1))
done

step "Switch, restart, check"
remote_cmd="sudo bash '$remote_dir/release.sh'"
for a in "${release_args[@]}"; do remote_cmd+=" '$a'"; done
if vm_ssh "$remote_cmd"; then
  vm_ssh "rm -rf '$remote_dir'" || true
  ok "the VM is on $RELEASE_ID and healthy"
else
  vm_ssh "rm -rf '$remote_dir'" || true
  die "the release failed its checks on the VM and went back by itself (see above). The site is on what it was running before."
fi

# ---- from the outside ----------------------------------------------------------------------------------
if [[ "$CHECK_PUBLIC" == 1 ]]; then
  step "From here, over the internet"
  if curl -fsS -m 15 -o /dev/null "https://$DOMAIN/health"; then
    ok "https://$DOMAIN/health answers"
    code="$(curl -s -m 20 -o /dev/null -w '%{http_code}' "https://$DOMAIN/v/open/" || true)"
    if [[ "$code" == 200 ]]; then ok "https://$DOMAIN/v/open/ answers 200"; else warn "https://$DOMAIN/v/open/ answered $code"; fi
  else
    warn "https://$DOMAIN did not answer yet. If the DNS record or the certificate is still settling this passes in a minute or two; on the VM:  ./ops.sh logs caddy"
  fi
  if [[ "$LIVE" == on ]]; then
    live_code="$(curl -s -m 15 -o "$work/live-health.json" -w '%{http_code}' "https://$DOMAIN/api/live/health" 2>/dev/null || true)"
    live_body="$(cat "$work/live-health.json" 2>/dev/null || true)"
    if [[ "$live_code" == 200 && "$live_body" =~ \"ready\":\ *true ]]; then
      ok "the live service is ready: https://$DOMAIN/api/brief, /api/fence and /mcp/*"
    elif [[ "$live_code" == 200 ]]; then
      warn "the live service answers but is still loading its store; ./ops.sh status in a minute"
    elif [[ "$live_code" == 404 ]]; then
      warn "the live service's route is not on yet (/mcp/* is still on the relay): run ./provision.sh"
    else
      warn "the live service did not answer at https://$DOMAIN/api/live/health ($live_code); ./ops.sh logs live"
    fi
  fi
  info "Claude Code:  claude mcp add --transport http edgewise-scoped https://$DOMAIN/mcp/scoped"
  info "              claude mcp add --transport http edgewise-open https://$DOMAIN/mcp/open"
  if [[ "$RUNNER" == on ]]; then
    health="$(curl -fsS -m 15 "https://$DOMAIN/api/compare/health" 2>/dev/null || true)"
    case "$health" in
      *'"live":true'*) ok "the compare runner is live: https://$DOMAIN/api/compare" ;;
      *'"ok":true'*) warn "the compare runner answers but is not live yet; the page plays the example run until it is. ./ops.sh runner check says why" ;;
      *) warn "the compare runner did not answer at https://$DOMAIN/api/compare/health; ./ops.sh logs runner" ;;
    esac
  fi
fi
