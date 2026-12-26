#!/bin/sh
# scripts/test.sh: unit, PTY integration, security and edge tests.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

need_tool blood
check_pins

# Hermetic zsh: never touch the user's rc or history.
TMPZDOTDIR=$(mktemp -d "${TMPDIR:-/tmp}/blood-zsh-test.XXXXXX")
trap 'rm -rf "$TMPZDOTDIR"' EXIT INT TERM
ZDOTDIR="$TMPZDOTDIR"
export ZDOTDIR
: > "$ZDOTDIR/.zsh_history"

info "unit tests (pure Blood core)"
if [ -f blood/package.blood ]; then
  blood test blood
else
  echo "no Blood package yet (M2)"
fi

info "PTY integration tests"
found_pty=0
for t in tests/pty/*; do
  [ -x "$t" ] || continue
  found_pty=1
  "$t"
done
[ "$found_pty" = 1 ] || echo "no PTY tests yet (M2)"

# Sanity: hermetic shell starts with the temporary ZDOTDIR.
"$ZSH_BIN" -f -c 'print -r -- hermetic-ok' | grep -q hermetic-ok || fail "hermetic zsh failed"

echo "test: OK"
