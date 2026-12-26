#!/bin/sh
# Shared helpers for scripts/*.sh. Source this file.
ROOT=$(CDPATH="" cd -- "$(dirname -- "$0")/.." && pwd)
# shellcheck source=/dev/null
. "$ROOT/toolchain/versions.env"

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
info() { printf '== %s\n' "$*"; }

need_tool() {
  command -v "$1" >/dev/null 2>&1 || fail "required tool missing: $1"
}

check_pins() {
  need_tool blood
  actual=$(blood --version 2>/dev/null | awk '{print $2}')
  [ "$actual" = "$BLOOD_VERSION" ] || fail "blood version $actual != pinned $BLOOD_VERSION (toolchain/versions.env)"
  [ -x "$ZSH_BIN" ] || fail "pinned zsh not found: $ZSH_BIN"
  # shellcheck disable=SC2016 # expanded by zsh, not this shell
  zactual=$("$ZSH_BIN" -f -c 'print -r -- $ZSH_VERSION')
  [ "$zactual" = "$ZSH_VERSION" ] || fail "zsh version $zactual != pinned $ZSH_VERSION"
}
