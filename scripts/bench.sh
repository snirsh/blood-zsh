#!/bin/sh
# scripts/bench.sh: keystroke latency p50/p95/p99 vs the original zsh plugins on fixed synthetic fixtures.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

need_tool python3
[ -f build/blood_zsh.so ] || fail "build/blood_zsh.so is missing: run scripts/build.sh"
plugins=$("$ROOT/scripts/original-plugins.sh")
ZSH_BIN="$ZSH_BIN" python3 -I bench/bench.py --plugins "$plugins" "$@"
