#!/usr/bin/env bash
# Install Claude Code, pinned, for the compare runner. Runs ON THE VM as root, from vm/provision.sh;
# safe to run again (a version already in place is left alone).
#
#   CLAUDE_CODE_VERSION=2.1.340 CLAUDE_CODE_METHOD=npm bash install-claude-code.sh
#
#   npm      the npm package @anthropic-ai/claude-code at exactly that version (npm checks the tarball's
#            integrity against the registry), on Debian's own Node.js. The default.
#   native   Anthropic's own installer (https://claude.ai/install.sh, which checks the binary's checksum),
#            asked for exactly that version; the one binary it installs is copied out. For the day the npm
#            package is missing.
#
# Either way the download and install run as an unprivileged user (nobody) in an empty scratch home, the
# result is owned by root and read-only to everyone else, and `claude --version` must name the pinned
# version before anything switches. Layout:
#   /opt/claude-code-<version>/bin/claude    one folder per version
#   /opt/claude-code                         a symlink to the live one, switched with one rename
# The runner calls /opt/claude-code/bin/claude. No sign-in happens here: the runner hands each run the
# token from Secret Manager (CLAUDE_CODE_OAUTH_TOKEN), and nothing on disk holds one.

set -Eeuo pipefail

: "${CLAUDE_CODE_VERSION:=2.1.340}"
: "${CLAUDE_CODE_METHOD:=npm}"
: "${CLAUDE_ROOT:=/opt}"
V="$CLAUDE_CODE_VERSION"
LINK="$CLAUDE_ROOT/claude-code"
DIR="$CLAUDE_ROOT/claude-code-$V"

say() { printf '==> %s\n' "$*"; }
die() { printf 'install-claude-code: %s\n' "$*" >&2; exit 1; }

[[ "$V" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "CLAUDE_CODE_VERSION is a version like 2.1.340"
[[ "$CLAUDE_CODE_METHOD" == npm || "$CLAUDE_CODE_METHOD" == native ]] || die "CLAUDE_CODE_METHOD is npm or native"

[[ ! -e "$LINK" || -L "$LINK" ]] || die "$LINK is a real folder, not the link this script manages; move it away first"
mkdir -p "$CLAUDE_ROOT"
# The scratch folder sits next to the result, so the last step is a rename, not a copy.
tmp="$(mktemp -d "$CLAUDE_ROOT/.claude-code-install.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
chmod 0755 "$tmp"

# Downloads, installers and the version check run as nobody when this runs as root (on the VM), as the
# caller otherwise.
as_builder() {
  if [[ "$(id -u)" == 0 ]]; then
    setpriv --reuid=nobody --regid=nogroup --clear-groups -- "$@"
  else
    "$@"
  fi
}
work="$tmp/work"
mkdir -p "$work/home"
if [[ "$(id -u)" == 0 ]]; then chown -R nobody:nogroup "$work"; fi

# What a binary says it is, asked the way the runner runs it: an environment built from nothing, a scratch
# home and config folder, no update check.
version_of() {
  local home="$work/check-$RANDOM"
  as_builder mkdir -p "$home/config"
  as_builder env -i HOME="$home" CLAUDE_CONFIG_DIR="$home/config" TMPDIR="$home" PATH=/usr/local/bin:/usr/bin:/bin \
    DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 LANG=C.UTF-8 \
    "$1" --version 2>/dev/null | head -n 1 || true
}
is_pinned() { [[ "$1" == "$V" || "$1" == "$V "* ]]; }

if [[ -L "$LINK" && "$(readlink "$LINK")" == "$DIR" && -x "$DIR/bin/claude" ]] && is_pinned "$(version_of "$DIR/bin/claude")"; then
  say "Claude Code $V is already live at $LINK/bin/claude"
  exit 0
fi

stage="$tmp/stage"
mkdir -p "$stage/bin"
case "$CLAUDE_CODE_METHOD" in
  npm)
    node_bin="$(command -v node 2>/dev/null || true)" npm_bin="$(command -v npm 2>/dev/null || true)"
    [[ -n "$node_bin" && -n "$npm_bin" ]] || die "node and npm are not installed"
    say "Claude Code $V from npm (node $("$node_bin" --version))"
    # npm by its full path, with node's folder first on the cleared PATH: the node and npm found here are
    # the ones that run.
    as_builder env -i HOME="$work/home" PATH="$(dirname "$node_bin"):/usr/local/bin:/usr/bin:/bin" \
      npm_config_cache="$work/npm-cache" npm_config_update_notifier=false npm_config_fund=false \
      npm_config_audit=false \
      "$npm_bin" install --global --prefix "$work/prefix" "@anthropic-ai/claude-code@$V" >/dev/null ||
      die "npm could not install @anthropic-ai/claude-code@$V"
    [[ -e "$work/prefix/bin/claude" ]] || die "the npm package put no bin/claude in place"
    cp -R "$work/prefix/." "$stage/"
    ;;
  native)
    command -v curl >/dev/null 2>&1 || die "curl is not installed"
    say "Claude Code $V from Anthropic's installer"
    curl -fsSL --proto '=https' --retry 3 -o "$tmp/install.sh" https://claude.ai/install.sh ||
      die "could not download https://claude.ai/install.sh"
    chmod 0644 "$tmp/install.sh"
    as_builder env -i HOME="$work/home" PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 DISABLE_AUTOUPDATER=1 \
      bash "$tmp/install.sh" "$V" >/dev/null || die "Anthropic's installer failed for $V"
    built="$work/home/.local/bin/claude"
    [[ -e "$built" ]] || die "the installer put no claude in ~/.local/bin"
    # Both sides resolved, so a folder reached through a symlink (macOS's /var, say) compares as itself.
    resolved="$(readlink -f "$built")" home_real="$(readlink -f "$work/home")"
    [[ "$resolved" == "$home_real/"* && -f "$resolved" ]] || die "the installed claude is not a file inside the scratch home"
    cp "$resolved" "$stage/bin/claude"
    ;;
esac

# Root owns it; nobody can change it; everybody may run it.
if [[ "$(id -u)" == 0 ]]; then chown -R root:root "$stage"; fi
chmod -R go-w,a+rX "$stage"
got="$(version_of "$stage/bin/claude")"
is_pinned "$got" || die "the new claude says '${got:-nothing}', not $V: nothing was switched"

rm -rf "$DIR.part"
mv "$stage" "$DIR.part"
rm -rf "$DIR"
mv "$DIR.part" "$DIR"
before="$(readlink "$LINK" 2>/dev/null || true)"
ln -sfn "$DIR" "$LINK.new"
mv -T "$LINK.new" "$LINK" 2>/dev/null || { rm -f "$LINK"; mv "$LINK.new" "$LINK"; }
# Keep the one before, for going back by hand (ln -sfn it and restart the runner); remove the rest.
for old in "$CLAUDE_ROOT"/claude-code-*; do
  [[ -d "$old" && "$old" != "$DIR" && "$old" != "$before" ]] && rm -rf "$old"
done
say "Claude Code live at $LINK/bin/claude: $got"
