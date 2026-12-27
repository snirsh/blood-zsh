#!/bin/sh
# scripts/build.sh: build/blood_zsh.so from the Blood staticlib and the C shim. The first run downloads
# what is missing of the pinned toolchain into .cache/.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

for t in clang nm make curl awk; do need_tool "$t"; done
use_pins
mkdir -p build include

blood build blood --emit staticlib --emit-header include/blood_zsh.h --rt-prefix blood_zsh \
  -o build/libblood_zsh.a
link_module build/libblood_zsh.a build/blood_zsh.so

echo "build: OK (build/blood_zsh.so)"
