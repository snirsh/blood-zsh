# Adapted: the original replaces the plugin's private _zsh_highlight_add_highlight to print the
# fallback chain "builtin,arg0". This tests the same chain through its public effect.
unset "ZSH_HIGHLIGHT_STYLES[builtin]"
BUFFER='type'

expected_region_highlight=(
  '1 4 arg0' # type
)
