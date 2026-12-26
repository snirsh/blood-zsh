#!/bin/sh
# scripts/bench.sh: keystroke latency p50/p95/p99 vs pure-zsh plugins on fixed synthetic fixtures.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"
cd "$ROOT"

check_pins

FIXTURES=bench/fixtures/corpus.txt
if [ ! -f "$FIXTURES" ]; then
  echo "bench: no fixtures yet (M4). Planned: 30-50 synthetic commands in $FIXTURES, timed with \$EPOCHREALTIME."
  echo "bench: OK (M1 scaffold)"
  exit 0
fi

TMPZDOTDIR=$(mktemp -d "${TMPDIR:-/tmp}/blood-zsh-bench.XXXXXX")
trap 'rm -rf "$TMPZDOTDIR"' EXIT INT TERM
ZDOTDIR="$TMPZDOTDIR"
export ZDOTDIR
mkdir -p bench/out
echo "bench: harness not implemented yet (M4)"
