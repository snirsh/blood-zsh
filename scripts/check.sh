#!/bin/sh
# scripts/check.sh: fail-closed verification gate.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

info "toolchain pins"
for t in blood clang shellcheck git awk python3; do need_tool "$t"; done
check_pins
printf 'blood %s, zsh %s (%s)\n' "$BLOOD_VERSION" "$ZSH_VERSION" "$ZSH_BIN"

info "shellcheck scripts"
shellcheck scripts/*.sh

info "zsh and Python syntax"
"$ZSH_BIN" -n zsh/blood-zsh.zsh
python3 -c 'import ast, sys; ast.parse(open(sys.argv[1]).read())' tests/pty/zle_test.py

info "Blood"
blood check
blood lint
blood test

info "pure core"
# `blood check` accepts all of these in blood/core, so the boundary needs its own gate.
impure='extern[[:space:]]+service|@export|@c_fn|@intrinsic|(^|[^[:alnum:]_])(needs|provide)([^[:alnum:]_]|$)|std\.(sys|os|ffi|Unsafe)([^[:alnum:]_]|$)|zsh_shim'
if grep -rnE "$impure" blood/core --include='*.blood' | grep -vE '^[^:]*:[0-9]+:[[:space:]]*//'; then
  fail "blood/core must stay free of FFI, host services and zsh"
fi

info "module (C shim with -Wall -Wextra -Werror)"
scripts/build.sh

info "compat workarounds"
found_repro=0
for f in compat/*repro*; do
  [ -e "$f" ] || continue
  found_repro=1
done
[ "$found_repro" = 1 ] || echo "no quarantined workarounds"

echo "check: OK"
