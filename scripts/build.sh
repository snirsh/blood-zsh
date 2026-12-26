#!/bin/sh
# scripts/build.sh: build/blood_zsh.so from the Blood staticlib and the C shim.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

for t in blood clang nm curl; do need_tool "$t"; done
check_pins
mkdir -p build include

blood build blood --emit staticlib --emit-header include/blood_zsh.h --rt-prefix blood_zsh \
  -o build/libblood_zsh.a
link_module build/libblood_zsh.a build/blood_zsh.so

# `-undefined dynamic_lookup` accepts any missing symbol, so look each one up in the pinned zsh.
nm -m build/blood_zsh.so | sed -n 's/.*(undefined) external \([^ ]*\) (dynamically looked up)/\1/p' |
  sort -u >build/undefined.txt
nm -gU -arch arm64e "$ZSH_BIN" | awk '{print $3}' | sort -u >build/zsh-exports.txt
missing=$(comm -23 build/undefined.txt build/zsh-exports.txt)
[ -z "$missing" ] || fail "symbols missing from $ZSH_BIN: $missing"

echo "build: OK (build/blood_zsh.so)"
