#!/bin/sh
# scripts/build.sh: build/blood_zsh.so from the Blood staticlib and the C shim.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

for t in blood clang nm curl awk; do need_tool "$t"; done
check_pins
mkdir -p build include

blood build blood --emit staticlib --emit-header include/blood_zsh.h --rt-prefix blood_zsh \
  -o build/libblood_zsh.a
link_module build/libblood_zsh.a build/blood_zsh.so

echo "build: OK (build/blood_zsh.so)"
