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

# link_module BLOOD_LIB OUT: link the C shim with a Blood library into a zsh module. Only the six
# module entry points are exported. The final mv gives OUT a new inode, because rewriting a signed
# image that a running zsh has mapped kills that zsh.
link_module() {
  headers=$("$ROOT/scripts/zsh-headers.sh")
  clang -bundle -undefined dynamic_lookup -arch arm64 -O2 -Wall -Wextra -Werror \
    -DHAVE_CONFIG_H -DMODULE "-DBLOOD_ZSH_TARGET_VERSION=\"$ZSH_VERSION\"" \
    -I"$ROOT/include" -I"$headers" -I"$headers/Src" \
    -Wl,-exported_symbol,_setup_ -Wl,-exported_symbol,_features_ -Wl,-exported_symbol,_enables_ \
    -Wl,-exported_symbol,_boot_ -Wl,-exported_symbol,_cleanup_ -Wl,-exported_symbol,_finish_ \
    "$ROOT/shim/zsh_shim.c" "$1" -o "$2.tmp"
  mv "$2.tmp" "$2"
}
