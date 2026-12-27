#!/bin/sh
# scripts/original-plugins.sh: print a directory with the pinned original plugins, downloading them on
# first use. The cache key is both checksums, so a new pin never reuses an old copy.
set -eu
# shellcheck source=scripts/lib.sh
. "$(dirname -- "$0")/lib.sh"

plugins="$ROOT/.cache/plugins-$ZSH_AUTOSUGGESTIONS_SHA256-$ZSH_SYNTAX_HIGHLIGHTING_SHA256"
if [ -d "$plugins" ]; then
  printf '%s\n' "$plugins"
  exit 0
fi

info "downloading the original plugins (first run only)" >&2
make_work_dir
mkdir "$work/plugins"
fetch "$ZSH_AUTOSUGGESTIONS_URL" "$ZSH_AUTOSUGGESTIONS_SHA256" "$work/zsh-autosuggestions" --strip-components 1
fetch "$ZSH_SYNTAX_HIGHLIGHTING_URL" "$ZSH_SYNTAX_HIGHLIGHTING_SHA256" "$work/zsh-syntax-highlighting" --strip-components 1
mv "$work/zsh-autosuggestions" "$work/zsh-syntax-highlighting" "$work/plugins"
keep "$work/plugins" "$plugins"
printf '%s\n' "$plugins"
