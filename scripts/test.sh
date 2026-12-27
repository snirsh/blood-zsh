#!/bin/sh
# scripts/test.sh [TEST...]: unit, FFI contract, PTY integration, security and edge tests. With names,
# only those of the PTY tests.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

need_tool python3
use_pins
info "build"
scripts/build.sh
mkdir -p build/fault

info "unit tests (Blood)"
blood test

info "FFI contract (real Blood library, no zsh)"
clang -Wall -Wextra -Werror -arch arm64 -Iinclude tests/ffi/contract_test.c build/libblood_zsh.a \
  -o build/contract_test
build/contract_test

info "PTY tests (integration, reload, security, edge, fault injection)"
clang -Wall -Wextra -Werror -arch arm64 -Iinclude -c tests/fault/trapping_blood.c \
  -o build/fault/trapping_blood.o
link_module build/fault/trapping_blood.o build/fault/blood_zsh.so
# Each test makes its own HOME and ZDOTDIR, so none can reach the user's files.
ZSH_BIN="$ZSH_BIN" tests/pty/zle_test.py "$@"

echo "test: OK"
