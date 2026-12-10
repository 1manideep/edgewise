#!/usr/bin/env bash
# Install the relate command line tool, pinned, for the compare runner's open side (Relate's own MCP
# server over the whole store). Runs ON THE VM as root, from vm/provision.sh; safe to run again.
#
#   RELATE_VERSION=v1.6.0 bash install-relate.sh
#
# The binary comes from Relate's GitHub release and is trusted only after two checks, the same two the
# bench's scripts/vm_setup.sh makes: the release's SHA256SUMS carries a valid signature by Relate's release
# key (relate-allowed-signers, next to this script, as published in Relate's official installer), and the
# binary's sha256 is the one SHA256SUMS lists for it. Then `relate --version` must name the pinned version.
# It goes to $RELATE_PREFIX/bin/relate (default /opt/relate), owned by root, read-only to everyone else.

set -Eeuo pipefail

: "${RELATE_VERSION:=v1.6.0}"
: "${RELATE_PREFIX:=/opt/relate}"
RELATE_DOWNLOAD_BASE='https://github.com/relatedb/relate/releases/download'
SIGNER='relate-release'
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$RELATE_PREFIX/bin/relate"

say() { printf '==> %s\n' "$*"; }
die() { printf 'install-relate: %s\n' "$*" >&2; exit 1; }

[[ "$RELATE_VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "RELATE_VERSION is a version like v1.6.0"
[[ -s "$HERE/relate-allowed-signers" ]] || die "relate-allowed-signers is missing next to this script"
for tool in curl ssh-keygen; do command -v "$tool" >/dev/null 2>&1 || die "$tool is not installed"; done

sha256_of() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

if [[ -x "$BIN" ]] && [[ "$("$BIN" --version 2>/dev/null | head -n 1)" == "Relate ${RELATE_VERSION}" ]]; then
  say "relate ${RELATE_VERSION} is already at $BIN"
  exit 0
fi

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64 | Linux-amd64) asset=relate-linux-amd64 ;;
  Linux-aarch64 | Linux-arm64) asset=relate-linux-arm64 ;;
  Darwin-arm64) asset=relate-darwin-arm64 ;;
  *) die "no relate build for $(uname -sm)" ;;
esac

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
say "relate ${RELATE_VERSION} ($asset)"
for f in SHA256SUMS SHA256SUMS.sig "$asset"; do
  curl -sSfL --proto '=https' --retry 3 -o "$tmp/$f" "$RELATE_DOWNLOAD_BASE/$RELATE_VERSION/$f" ||
    die "could not download $f of ${RELATE_VERSION}"
done
ssh-keygen -Y verify -f "$HERE/relate-allowed-signers" -I "$SIGNER" -n "$SIGNER" \
  -s "$tmp/SHA256SUMS.sig" <"$tmp/SHA256SUMS" >/dev/null 2>&1 ||
  die "the signature on SHA256SUMS is not Relate's release key: nothing was installed"
expected="$(grep -E "^[0-9a-fA-F]{64}[[:space:]]+\*?${asset}\$" "$tmp/SHA256SUMS" | head -n 1 | cut -c1-64)"
[[ -n "$expected" ]] || die "SHA256SUMS has no line for $asset"
actual="$(sha256_of "$tmp/$asset")"
[[ "$(printf '%s' "$expected" | tr 'A-F' 'a-f')" == "$actual" ]] ||
  die "$asset does not match its line in the signed SHA256SUMS: nothing was installed"
chmod 0755 "$tmp/$asset"
got="$("$tmp/$asset" --version 2>/dev/null | head -n 1 || true)"
[[ "$got" == "Relate ${RELATE_VERSION}" ]] || die "the binary says '${got}', not 'Relate ${RELATE_VERSION}'"

install -d -m 0755 "$RELATE_PREFIX" "$RELATE_PREFIX/bin"
install -m 0755 "$tmp/$asset" "$BIN.new"
mv -f "$BIN.new" "$BIN"
say "relate installed at $BIN: $got (signature and sha256 checked)"
