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

blood_version() { blood --version 2>/dev/null | awk '{print $2}'; }

# use_pins: check for the pinned zsh, and put the pinned Blood first in PATH if it is not there already.
use_pins() {
  [ "$(uname -sm)" = "Darwin arm64" ] || fail "blood-zsh needs macOS on Apple silicon, this is $(uname -sm)"
  [ -x "$ZSH_BIN" ] || fail "pinned zsh not found: $ZSH_BIN"
  # shellcheck disable=SC2016 # expanded by zsh, not this shell
  zactual=$("$ZSH_BIN" -f -c 'print -r -- $ZSH_VERSION')
  [ "$zactual" = "$ZSH_VERSION" ] || fail "zsh version $zactual != pinned $ZSH_VERSION"
  # shellcheck disable=SC2016
  zactual=$("$ZSH_BIN" -f -c 'print -r -- $ZSH_PATCHLEVEL')
  [ "$zactual" = "$ZSH_PATCHLEVEL" ] || fail "zsh patchlevel $zactual != pinned $ZSH_PATCHLEVEL"
  [ "$(blood_version)" = "$BLOOD_VERSION" ] || {
    blood=$("$ROOT/scripts/blood.sh")
    PATH="$blood:$PATH"
    [ "$(blood_version)" = "$BLOOD_VERSION" ] || fail "$blood is not Blood $BLOOD_VERSION"
  }
}

# make_work_dir: set $work to a new directory, removed when the script ends. It is not in the checkout,
# because zsh's configure script cannot handle every character that a path may have.
make_work_dir() {
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT INT TERM
}

# fetch URL SHA256 DIR: unpack a pinned archive into DIR. $3.archive holds it meanwhile.
# Further arguments go to tar.
fetch() {
  url=$1 sum=$2 dir=$3
  shift 3
  curl -fsSL --retry 3 "$url" -o "$dir.archive" || fail "cannot download $url"
  echo "$sum  $dir.archive" | shasum -a 256 -c - >/dev/null ||
    fail "checksum mismatch for $url (toolchain/versions.env)"
  mkdir -p "$dir"
  tar xf "$dir.archive" -C "$dir" "$@"
}

# keep DIR CACHED: move DIR to its place in .cache. CACHED appears only once it is complete, also if DIR
# is on another volume.
keep() {
  mkdir -p "$ROOT/.cache"
  mv "$1" "$2.$$"
  mv "$2.$$" "$2"
}

# link_module BLOOD_LIB OUT: link the C shim with a Blood library into a zsh module. OUT appears only
# once it passes verify_module, and always as a new file, because rewriting a signed image that a
# running zsh has mapped kills that zsh.
link_module() {
  headers=$("$ROOT/scripts/zsh-headers.sh")
  clang -bundle -undefined dynamic_lookup -arch arm64 -O2 -Wall -Wextra -Werror \
    -DHAVE_CONFIG_H -DMODULE "-DBLOOD_ZSH_TARGET_VERSION=\"$ZSH_VERSION\"" \
    -I"$ROOT/include" -I"$headers" -I"$headers/Src" \
    -Wl,-exported_symbol,_setup_ -Wl,-exported_symbol,_features_ -Wl,-exported_symbol,_enables_ \
    -Wl,-exported_symbol,_boot_ -Wl,-exported_symbol,_cleanup_ -Wl,-exported_symbol,_finish_ \
    "$ROOT/shim/zsh_shim.c" "$ROOT/shim/facts.c" "$1" -o "$2.$$"
  problem=$(verify_module "$2.$$")
  if [ -n "$problem" ]; then
    rm -f "$2.$$"
    fail "$2: $problem"
  fi
  mv "$2.$$" "$2"
}

# verify_module FILE: print what is wrong with a linked module, or nothing. The linker's
# `-undefined dynamic_lookup` accepts any missing symbol, so look each one up in the pinned zsh.
verify_module() {
  missing=$({
    nm -gU -arch arm64e "$ZSH_BIN" | awk '{ print "has", $3 }'
    nm -m "$1" | sed -nE 's/.*\(undefined\) (weak )?external ([^ ]*) \(dynamically looked up\)/needs \2/p'
  } | awk '$1 == "has" { has[$2] } $1 == "needs" && !($2 in has) { print $2 }')
  [ -z "$missing" ] || echo "symbols missing from $ZSH_BIN:" "$missing"
  exports=$(nm -gU "$1" | awk '{ print $3 }' | sort | tr '\n' ' ')
  [ "$exports" = "_boot_ _cleanup_ _enables_ _features_ _finish_ _setup_ " ] ||
    echo "unexpected exports: $exports"
}
