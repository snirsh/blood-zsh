#!/bin/sh
# scripts/blood.sh: print a directory with the pinned Blood compiler, downloading it on first use (130 MB).
# The cache key is the checksum, so a new pin never reuses an old compiler.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"

blood="$ROOT/.cache/blood-$BLOOD_SHA256"
if [ ! -d "$blood" ]; then
  info "downloading Blood $BLOOD_VERSION (first run only)" >&2
  make_work_dir
  fetch "$BLOOD_URL" "$BLOOD_SHA256" "$work/blood"
  keep "$work/blood" "$blood"
fi
printf '%s\n' "$blood"
