# The original from scripts/original-plugins.sh.
source ${CF_PLUGINS:?}/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh
# With SH_GLOB on, the dispatcher of add-zle-hook-widget fails ("No such widget `1:...'"), and the
# original paints nothing. The fuzzer sets such options, so there the hook is the plugin's own.
[[ -z ${CF_WORLD-} ]] || zle -N zle-line-pre-redraw _zsh_highlight__zle-line-pre-redraw
