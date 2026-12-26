#!/bin/sh
# scripts/zsh-headers.sh: print a directory with the pinned zsh's module headers, generating it on
# first use. The cache key is the source checksum, so a new pin never reuses old headers.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"

headers="$ROOT/.cache/zsh-headers-$ZSH_SOURCE_SHA256"
if [ -d "$headers" ]; then
  printf '%s\n' "$headers"
  exit 0
fi

info "generating zsh $ZSH_VERSION headers (first run only)" >&2
mkdir -p "$ROOT/.cache"
work=$(mktemp -d "$ROOT/.cache/work.XXXXXX")
trap 'rm -rf "$work"' EXIT INT TERM
mkdir "$work/src"

curl -fsSL --retry 3 "$ZSH_SOURCE_URL" -o "$work/zsh.tar" || fail "cannot download $ZSH_SOURCE_URL"
echo "$ZSH_SOURCE_SHA256  $work/zsh.tar" | shasum -a 256 -c - >/dev/null ||
  fail "checksum mismatch for $ZSH_SOURCE_URL (toolchain/versions.env)"
tar xf "$work/zsh.tar" -C "$work/src" --strip-components 1

cd "$work/src"
grep -qx "VERSION=$ZSH_VERSION" Config/version.mk || fail "zsh source is not version $ZSH_VERSION"
grep -qF "\"$ZSH_PATCHLEVEL\"" Src/patchlevel.h.release || fail "zsh source is not $ZSH_PATCHLEVEL"
{ ./configure --enable-multibyte && make -C Src headers; } >"$work/log" 2>&1 || {
  tail -20 "$work/log" >&2
  fail "cannot generate zsh headers"
}

mkdir -p "$work/headers/Src"
cp config.h "$work/headers/"
cp Src/*.h Src/*.epro Src/zsh.mdh "$work/headers/Src/"
mv "$work/headers" "$headers"
printf '%s\n' "$headers"
