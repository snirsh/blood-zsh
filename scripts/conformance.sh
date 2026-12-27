#!/bin/sh
# scripts/conformance.sh [cases|fuzz [ARGUMENT...]]: compare the highlighter with the original one, in a
# live ZLE, on the original's own test cases (`cases`) and on fixed and random lines of our own (`fuzz`).
# Needs the network once.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

need_tool python3
[ -f build/blood_zsh.so ] || fail "build/blood_zsh.so is missing: run scripts/build.sh"
plugins=$("$ROOT/scripts/original-plugins.sh")
export ZSH_BIN

compare() {
  part=$1
  shift
  info "conformance: $part"
  python3 -I "tests/conformance/$part.py" --plugins "$plugins" "$@"
}
case ${1-} in
  '') compare cases && compare fuzz ;;
  cases|fuzz) compare "$@" ;;
  *) fail "usage: scripts/conformance.sh [cases|fuzz [ARGUMENT...]]" ;;
esac
