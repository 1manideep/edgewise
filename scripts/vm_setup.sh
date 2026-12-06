#!/usr/bin/env bash
# Prepare a Debian or Ubuntu machine (x86_64 or arm64) to run scripts/check_1m.py. Safe to run again:
# every step checks what is already there and skips it.
#
# Run it from the root of an Edgewise checkout:
#
#   bash scripts/vm_setup.sh [--model-tar FILE] [--demo-store FILE] [--no-apt] [--no-relate-cli]
#
#   --model-tar FILE   a tar (optionally .zst) of ~/.cache/edgewise/fastembed copied from another
#                      machine; without it the pinned model downloads on first use (sha256 checked by
#                      src/edgewise/embed.py).
#   --demo-store FILE  the counted demo store (data/demo-v2.rl, optionally .zst); copied into data/.
#   --no-apt           skip the system packages (no sudo needed then).
#   --no-relate-cli    skip the relate command line tool (tile compaction is then skipped too).
#
# What it sets up:
#   1. system packages: python3-venv, git, ripgrep, bsdtar (libarchive-tools), GNU time, rsync, zstd
#   2. .venv in the checkout with `pip install -e '.[dev]'` plus pytest-xdist
#   3. the relate CLI v1.5.0 in ~/.local/bin, checked against the release's signed SHA256SUMS
#   4. the embedding model cache and the demo store, when given
# It never asks for or stores a key of any kind.
set -euo pipefail

RELATE_VERSION=v1.5.0
# Relate's release signing key, as published in its official installer (https://relatedb.ai/install.sh).
RELATE_SIGNER='relate-release'
RELATE_SIGNING_KEY='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHgv/GHY5mtv/HopH/J/T7KrTT7eOVFEG2ueT4iRKwbK relate-release'
RELATE_DOWNLOAD_BASE='https://github.com/relatedb/relate/releases/download'

model_tar=""
demo_store=""
do_apt=1
do_relate=1
while [ $# -gt 0 ]; do
	case "$1" in
	--model-tar) model_tar=$2; shift 2 ;;
	--demo-store) demo_store=$2; shift 2 ;;
	--no-apt) do_apt=0; shift ;;
	--no-relate-cli) do_relate=0; shift ;;
	-h | --help) sed -n '2,20p' "$0"; exit 0 ;;
	*) echo "vm_setup: unknown option $1" >&2; exit 2 ;;
	esac
done

[ -f pyproject.toml ] && [ -d src/edgewise ] || {
	echo "vm_setup: run this from the root of an Edgewise checkout" >&2
	exit 2
}
root=$(pwd)
say() { printf 'vm_setup: %s\n' "$*"; }

# 1. System packages.
if [ "$do_apt" = 1 ]; then
	need=""
	for pkg in python3-venv python3-dev git ripgrep libarchive-tools time rsync zstd build-essential; do
		dpkg -s "$pkg" >/dev/null 2>&1 || need="$need $pkg"
	done
	if [ -n "$need" ]; then
		say "installing$need"
		sudo apt-get update -qq
		sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $need >/dev/null
	else
		say "system packages already present"
	fi
fi

# 2. The virtual environment.
if [ ! -x .venv/bin/python ]; then
	say "creating .venv"
	python3 -m venv .venv
fi
if ! .venv/bin/python -c "import edgewise, relate, fastembed, pytest, xdist" >/dev/null 2>&1 ||
	[ "$(.venv/bin/python -c 'import edgewise,os;print(os.path.realpath(edgewise.__file__))')" != "$root/src/edgewise/__init__.py" ]; then
	say "installing the package and dev tools"
	.venv/bin/python -m pip install -q --upgrade pip
	.venv/bin/python -m pip install -q -e '.[dev]' pytest-xdist==3.8.0
else
	say ".venv already has edgewise (editable, this checkout), relate, fastembed and pytest"
fi
.venv/bin/python -c "import relate, edgewise; print('vm_setup: relate-db', relate.__version__ if hasattr(relate, '__version__') else '?', 'edgewise at', edgewise.__file__)"

# 3. The relate command line tool (the Python package is the library only).
if [ "$do_relate" = 1 ]; then
	bin="$HOME/.local/bin/relate"
	if [ -x "$bin" ] && "$bin" --version 2>/dev/null | grep -q "Relate ${RELATE_VERSION}"; then
		say "relate CLI ${RELATE_VERSION} already at $bin"
	else
		case "$(uname -s)-$(uname -m)" in
		Linux-x86_64 | Linux-amd64) asset=relate-linux-amd64 ;;
		Linux-aarch64 | Linux-arm64) asset=relate-linux-arm64 ;;
		Darwin-arm64) asset=relate-darwin-arm64 ;;
		*) echo "vm_setup: no relate CLI build for $(uname -sm)" >&2; exit 1 ;;
		esac
		tmp=$(mktemp -d)
		trap 'rm -rf "$tmp"' EXIT
		for f in SHA256SUMS SHA256SUMS.sig "$asset"; do
			curl -sSfL --proto '=https' -o "$tmp/$f" "$RELATE_DOWNLOAD_BASE/$RELATE_VERSION/$f"
		done
		printf '%s %s\n' "$RELATE_SIGNER" "$RELATE_SIGNING_KEY" >"$tmp/allowed_signers"
		ssh-keygen -Y verify -f "$tmp/allowed_signers" -I "$RELATE_SIGNER" -n "$RELATE_SIGNER" \
			-s "$tmp/SHA256SUMS.sig" <"$tmp/SHA256SUMS" >/dev/null
		expected=$(grep -E "^[0-9a-fA-F]{64}[[:space:]]+\*?${asset}\$" "$tmp/SHA256SUMS" | head -n 1 | awk '{print $1}')
		[ -n "$expected" ] || { echo "vm_setup: SHA256SUMS has no entry for $asset" >&2; exit 1; }
		(cd "$tmp" && printf '%s  %s\n' "$expected" "$asset" | sha256sum -c - >/dev/null)
		mkdir -p "$HOME/.local/bin"
		install -m 0755 "$tmp/$asset" "$bin"
		say "relate CLI installed: $("$bin" --version | head -n 1) (signature and sha256 checked)"
	fi
fi

# 4. Model cache and demo store.
cache="${EDGEWISE_MODEL_CACHE:-$HOME/.cache/edgewise/fastembed}"
if [ -n "$model_tar" ]; then
	if compgen -G "$cache/models--*" >/dev/null; then
		say "model cache already at $cache"
	else
		mkdir -p "$(dirname "$cache")"
		case "$model_tar" in
		*.zst) zstd -dc "$model_tar" | tar --warning=no-unknown-keyword -xf - -C "$(dirname "$cache")" ;;
		*) tar --warning=no-unknown-keyword -xf "$model_tar" -C "$(dirname "$cache")" ;;
		esac
		say "model cache unpacked into $cache"
	fi
fi
if [ -n "$demo_store" ]; then
	if [ -f data/demo-v2.rl ]; then
		say "data/demo-v2.rl already present"
	else
		case "$demo_store" in
		*.zst) zstd -dc "$demo_store" >data/demo-v2.rl.part ;;
		*) cp "$demo_store" data/demo-v2.rl.part ;;
		esac
		mv data/demo-v2.rl.part data/demo-v2.rl
		say "data/demo-v2.rl copied ($(du -h data/demo-v2.rl | cut -f1))"
	fi
fi

# The model loads and embeds (and its weights match the pin) before any long run depends on it.
.venv/bin/python - <<'EOF' || echo "vm_setup: model check failed (it downloads on first use if the network allows)" >&2
from edgewise.embed import FastEmbedder
v = FastEmbedder().embed_passages(["a quick check"])
print(f"vm_setup: embedder ok, dim {len(v[0])}")
EOF
say "done"
