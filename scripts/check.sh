#!/bin/sh
# scripts/check.sh: fail-closed verification gate.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

info "toolchain pins"
for t in clang shellcheck git awk python3; do need_tool "$t"; done
use_pins
printf 'blood %s, zsh %s (%s)\n' "$BLOOD_VERSION" "$ZSH_VERSION" "$ZSH_BIN"

info "shellcheck scripts"
shellcheck scripts/*.sh

info "zsh and Python syntax"
for f in zsh/*.zsh bench/shell.zsh tests/conformance/*.zsh tests/conformance/impl/*.zsh; do
  "$ZSH_BIN" -n "$f"
done
# A parameter in a [[ ]] pattern can break that line for good; the top of the glue says why.
if grep -nE '^ *([^# ].*)?\[\[.* (=|==|!=) [^]&|]*\$' zsh/*.zsh; then
    echo "zsh/: compare with _blood-zsh-same instead" >&2
    exit 1
fi
python3 -c 'import ast, sys
for name in sys.argv[1:]: ast.parse(open(name).read(), name)' tests/pty/*.py tests/conformance/*.py bench/*.py bench/charts/*.py

info "Blood"
blood check
blood lint
blood test

info "pure core"
# `blood check` accepts FFI and host services in blood/core, so the boundary needs its own gate. It
# drops comments and strings (except ones with `${..}`, which hold code), then allows only the listed
# parts of std. Extend the list only with modules that cannot reach the host.
[ -f blood/core/package.blood ] || fail "blood/core is missing"
impure=$(find blood/core -name '*.blood' | while IFS= read -r f; do
  sed -E 's/"([^"\\$]|\\.|\$[^{])*"/""/g; s,//.*,,' "$f" |
    awk -v f="$f" '{
      line = $0
      bad = line ~ /extern[ \t]+service|@export|@c_fn|@intrinsic/ ||
            line ~ /(^|[^A-Za-z0-9_])(needs|provide|allow_ffi|ffi)([^A-Za-z0-9_]|$)/
      while (match(line, /std\.[A-Za-z0-9_#]+/)) {
        name = substr(line, RSTART + 4, RLENGTH - 4)
        if (name !~ /^(bytes|hash|text|num|slice|Malformed)$/) bad = 1
        line = substr(line, RSTART + RLENGTH)
      }
      if (bad) print f ":" NR ": " $0
    }'
done)
[ -z "$impure" ] || fail "blood/core must stay free of FFI, host services and zsh:
$impure"

info "module (C shim with -Wall -Wextra -Werror)"
scripts/build.sh

info "compat workarounds"
for f in compat/*repro*; do
  [ -e "$f" ] || { echo "no quarantined workarounds"; break; }
  [ -x "$f" ] || fail "$f must be executable, so that this gate can run it"
  "$f" || fail "$f"
done

echo "check: OK"
