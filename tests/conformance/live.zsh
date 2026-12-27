# The zsh side of live.py. An interactive `zsh -f` sources it at its first prompt.
#
# In: $CF_HOME (state directory of this shell) and $CF_IMPL (a file that loads the highlighter under test).
#
# A live region_highlight holds attributes, not style names, so every style gets a 24-bit colour of
# its own, #0100NN, where NN is its index in CF_STYLE_NAMES. zsh reports such a colour unchanged.
PS1='> ' PS2='+ ' PROMPT_EOL_MARK=
unset HISTFILE
bindkey -e
zmodload zsh/parameter zsh/zleparameter zsh/datetime zsh/mapfile

typeset -ga CF_STYLE_NAMES
CF_STYLE_NAMES=(
  default unknown-token reserved-word suffix-alias global-alias alias builtin function command
  hashed-command precommand commandseparator autodirectory path path_prefix path_pathseparator
  path_prefix_pathseparator globbing history-expansion command-substitution
  command-substitution-quoted command-substitution-unquoted command-substitution-delimiter
  command-substitution-delimiter-quoted command-substitution-delimiter-unquoted
  process-substitution process-substitution-delimiter single-hyphen-option double-hyphen-option
  back-quoted-argument back-quoted-argument-unclosed back-quoted-argument-delimiter
  single-quoted-argument single-quoted-argument-unclosed double-quoted-argument
  double-quoted-argument-unclosed dollar-quoted-argument dollar-quoted-argument-unclosed rc-quote
  dollar-double-quoted-argument back-double-quoted-argument back-dollar-quoted-argument assign
  redirection comment named-fd numeric-fd arg0 arithmetic-expansion
)
typeset -gA CF_COLOUR
() {
  emulate -L zsh
  local name; integer i
  for name in "${CF_STYLE_NAMES[@]}"; do
    CF_COLOUR[$name]="fg=#0100$(( [##16] ++i + 15 ))"
  done
}

# The user's styles, set before the plugin starts: those in $CF_STYLES, or else all but the separators,
# as in the original's tests, and thus never a fallback.
typeset -gA ZSH_HIGHLIGHT_STYLES
() {
  emulate -L zsh
  local name
  for name in ${=CF_STYLES-${CF_STYLE_NAMES:#*_pathseparator}}; do
    ZSH_HIGHLIGHT_STYLES[$name]=$CF_COLOUR[$name]
  done
}

source $CF_IMPL

# A case may set styles to made-up values, of which only this counts: are two of them equal? In the
# original's tests every other style is unset. Gives each such style its colour, or its base's.
cf-translate-styles() {
  emulate -L zsh
  local name base value
  local -A given
  for name value in "${(@kv)ZSH_HIGHLIGHT_STYLES}"; do
    [[ -z $value || $value == "${CF_COLOUR[$name]-}" ]] || given[$name]=$value
  done
  for name value in "${(@kv)given}"; do
    base=${name%_pathseparator}
    if [[ $base != $name && ${given[$base]-} == $value ]]; then
      ZSH_HIGHLIGHT_STYLES[$name]=$CF_COLOUR[$base]
    else
      ZSH_HIGHLIGHT_STYLES[$name]=$CF_COLOUR[$name]
    fi
  done
}

# Runs the hook $1 the way ZLE does: in a widget scope of its own, with fresh special parameters.
cf-hook() { zle $1 -f nolast -Nw }

# Appends the live regions to file $1: one record, NUL-terminated, entries separated by \1.
cf-dump-regions() { emulate -L zsh; print -rn -- "${(pj:\1:)region_highlight}"$'\0' >> $1 }

# ^X r: one conformance case. The case is sourced inside a widget, so its BUFFER=, CURSOR=, MARK=
# and REGION_ACTIVE= are the live ones, and its `local` parameters stay visible to the hook, like in
# the original's driver. WIDGET and PREBUFFER are read-only in a widget: they are shadowed here, and
# the hook sees the real ones again.
cf-run-case() {
  local -h WIDGET= PREBUFFER=
  local skip_test= fail_test= expected_mismatch= REPLY=
  local -h unsorted=0
  local -a expected_region_highlight
  integer CF_STATUS=0
  builtin cd -q -- $CF_HOME/cwd
  BUFFER=
  () {
    source $CF_HOME/case.zsh || CF_STATUS=$?
    (( $#skip_test || $#fail_test )) && return
    [[ -s $CF_HOME/sets-cursor ]] || CURSOR=$#BUFFER
    cf-translate-styles
    if [[ $WIDGET == zle-line-finish ]]; then
      cf-hook zle-line-pre-redraw
      cf-hook zle-line-finish
    else
      cf-hook zle-line-pre-redraw
    fi
    cf-dump-regions $CF_HOME/regions
  }
  cf-report-case
}
cf-report-case() {
  emulate -L zsh
  local entry
  for entry in "${expected_region_highlight[@]}"; do
    print -rn -- "${(pj:\1:)${(z)entry}}"$'\0'
  done > $CF_HOME/expected
  print -rN -- $CF_STATUS "$BUFFER" "$PREBUFFER" "$skip_test" "$fail_test" "$expected_mismatch" "$unsorted" > $CF_HOME/case-info
}
cf-case-widget() {
  { cf-run-case } 2> $CF_HOME/stderr
  print -rn -- "$PREBUFFER" > $CF_HOME/prebuffer-live
  print -n done > $CF_HOME/finished
}
zle -N cf-case-widget
bindkey '^Xr' cf-case-widget

# ^X f: a batch of whole buffers, separated by NUL in $CF_HOME/lines.
# regions: per buffer, as above. times: seconds spent in the hook. at: the buffer being painted.
# stderr: \1, the buffer's number and \2 come before what the hook printed for it.
cf-batch-widget() {
  # `always`: an error in the hook or here must end the batch at once, not look like a hang.
  { cf-run-batch 2> $CF_HOME/stderr } always {
    TRY_BLOCK_ERROR=0
    print -n done > $CF_HOME/finished
  }
}
cf-run-batch() {
  # The user's options are in force here, KSH_ARRAYS perhaps among them: brace and quote everything.
  local cf_line cf_file="${mapfile[$CF_HOME/lines]}"
  local -a cf_lines cf_times
  local -F cf_start
  integer cf_n=0
  cf_lines=( "${(0@)cf_file}" )
  : > $CF_HOME/regions
  print -rn -- "$PREBUFFER" > $CF_HOME/prebuffer-live
  for cf_line in "${cf_lines[@]}"; do
    print -n $(( ++cf_n )) >| $CF_HOME/at
    print -u2 -rn -- $'\1'$cf_n$'\2'
    BUFFER="$cf_line"; CURSOR=${#BUFFER}
    # As at a new prompt: the original remembers types of words, and what it says then depends on earlier lines.
    [[ -z ${_zsh_highlight_main__command_type_cache+x} ]] || typeset -gA _zsh_highlight_main__command_type_cache=()
    cf_start=$EPOCHREALTIME
    cf-hook zle-line-pre-redraw
    cf_times+=( $(( EPOCHREALTIME - cf_start )) )
    cf-dump-regions $CF_HOME/regions
  done
  BUFFER=
  print -rl -- "${cf_times[@]}" > $CF_HOME/times
  print -n all > $CF_HOME/at
}
zle -N cf-batch-widget

# ^X g: records what ZLE itself has painted for typed keys. It calls no hook.
cf-typed-widget() {
  cf-dump-regions $CF_HOME/regions
  print -rn -- "$BUFFER" > $CF_HOME/buffer
  BUFFER= REGION_ACTIVE=0
  zle -K main
  print -n done > $CF_HOME/finished
}
zle -N cf-typed-widget
for cf_keymap in emacs viins vicmd; do
  bindkey -M $cf_keymap '^Xf' cf-batch-widget
  bindkey -M $cf_keymap '^Xg' cf-typed-widget
done

print -n done > $CF_HOME/finished
