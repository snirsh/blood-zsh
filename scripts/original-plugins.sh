#!/bin/sh
# scripts/original-plugins.sh: print a directory with the pinned original plugins, downloading them on
# first use. The cache key is both checksums, so a new pin never reuses an old copy.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"

plugins="$ROOT/.cache/plugins-$ZSH_AUTOSUGGESTIONS_SHA256-$ZSH_SYNTAX_HIGHLIGHTING_SHA256"
if [ -d "$plugins" ]; then
  printf '%s\n' "$plugins"
  exit 0
fi

info "downloading the original plugins (first run only)" >&2
mkdir -p "$ROOT/.cache"
work=$(mktemp -d "$ROOT/.cache/work.XXXXXX")
trap 'rm -rf "$work"' EXIT INT TERM

# fetch NAME URL SHA256
fetch() {
  mkdir -p "$work/plugins/$1"
  curl -fsSL --retry 3 "$2" -o "$work/$1.tar" || fail "cannot download $2"
  echo "$3  $work/$1.tar" | shasum -a 256 -c - >/dev/null || fail "checksum mismatch for $2 (toolchain/versions.env)"
  tar xf "$work/$1.tar" -C "$work/plugins/$1" --strip-components 1
}
fetch zsh-autosuggestions "$ZSH_AUTOSUGGESTIONS_URL" "$ZSH_AUTOSUGGESTIONS_SHA256"
fetch zsh-syntax-highlighting "$ZSH_SYNTAX_HIGHLIGHTING_URL" "$ZSH_SYNTAX_HIGHLIGHTING_SHA256"

mv "$work/plugins" "$plugins"
printf '%s\n' "$plugins"
