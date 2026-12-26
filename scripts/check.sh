#!/bin/sh
# scripts/check.sh: fail-closed verification gate.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

info "toolchain pins"
for t in blood clang shellcheck git awk; do need_tool "$t"; done
check_pins
printf 'blood %s, zsh %s (%s)\n' "$BLOOD_VERSION" "$ZSH_VERSION" "$ZSH_BIN"

info "shellcheck scripts"
shellcheck scripts/*.sh

info "C shim"
found_c=0
for f in shim/*.c; do
  [ -f "$f" ] || continue
  found_c=1
  clang -Wall -Wextra -Werror -fsyntax-only -arch arm64 "$f"
done
[ "$found_c" = 1 ] || echo "no C shim yet (M2)"

info "Blood"
if [ -f blood/package.blood ]; then
  blood check blood
  blood lint blood
  blood test blood
else
  echo "no Blood package yet (M2)"
fi

info "compat workarounds"
found_repro=0
for f in compat/*repro*; do
  [ -e "$f" ] || continue
  found_repro=1
done
[ "$found_repro" = 1 ] || echo "no quarantined workarounds"

echo "check: OK"
