# blood-zsh: the ZLE glue. blood-zsh.zsh loads it, inside of a function.
#
# blood/core finds the suggestions and highlights. This file does what needs zsh itself: noticing
# which widget ran, moving the cursor, and sharing the display with other plugins. The settings,
# widget lists and accept rules come from zsh-autosuggestions v0.7.1; NOTICE has its licence.
#
# Never write `[[ $a == "$b" ]]`, or any other parameter in a pattern of [[ ]] or `case`. If ^C or a
# failing trap arrives just before zsh 5.9 substitutes `$b`, it caches the text `$b` itself as the
# pattern, and that line of the function stays wrong until the shell ends. scripts/check.sh looks for [[ ]].
() {
  emulate -L zsh
  zmodload -e blood_zsh || [[ -e $1/blood_zsh.so ]] || {
    print -ru2 -- "blood-zsh: $1/blood_zsh.so is missing. Run ${1:h}/scripts/build.sh"
    return 1
  }
  (( ${module_path[(Ie)$1]} )) || module_path+=("$1")
  zmodload zsh/zle blood_zsh || {
    print -ru2 -- "blood-zsh: cannot load into this zsh $ZSH_VERSION. It works only in macOS's own /bin/zsh."
    return 1
  }
} "${${(%):-%x}:A:h:h}/build" || return

# Settings the user has not made yet. The other ones, unset by default, are
# ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE and ZSH_AUTOSUGGEST_HISTORY_IGNORE.
() {
  emulate -L zsh
  (( $+ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE )) || typeset -g ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE='fg=8'
  # The core knows the default styles. The array is there so that ZSH_HIGHLIGHT_STYLES[path]=... works.
  (( $+ZSH_HIGHLIGHT_STYLES )) || typeset -gA ZSH_HIGHLIGHT_STYLES
  (( $+ZSH_AUTOSUGGEST_CLEAR_WIDGETS )) || typeset -ga ZSH_AUTOSUGGEST_CLEAR_WIDGETS=(
    history-search-forward history-search-backward
    history-beginning-search-forward history-beginning-search-backward
    history-beginning-search-forward-end history-beginning-search-backward-end
    history-substring-search-up history-substring-search-down
    up-line-or-beginning-search down-line-or-beginning-search
    up-line-or-history down-line-or-history
    accept-line copy-earlier-word
  )
  (( $+ZSH_AUTOSUGGEST_ACCEPT_WIDGETS )) || typeset -ga ZSH_AUTOSUGGEST_ACCEPT_WIDGETS=(
    forward-char end-of-line vi-forward-char vi-end-of-line vi-add-eol
  )
  (( $+ZSH_AUTOSUGGEST_EXECUTE_WIDGETS )) || typeset -ga ZSH_AUTOSUGGEST_EXECUTE_WIDGETS=()
  (( $+ZSH_AUTOSUGGEST_PARTIAL_ACCEPT_WIDGETS )) || typeset -ga ZSH_AUTOSUGGEST_PARTIAL_ACCEPT_WIDGETS=(
    forward-word emacs-forward-word
    vi-forward-word vi-forward-word-end vi-forward-blank-word vi-forward-blank-word-end
    vi-find-next-char vi-find-next-char-skip
  )
  # What the glue last showed at each level of recursive-edit: the suggestion, the buffer it was made
  # for, and how many functions ZLE runs under. Widgets such as read-from-minibuffer bring back the
  # outer level's display when they return. Sourcing this file again keeps it all.
  (( $+_blood_zsh_suggestions )) ||
    typeset -ga _blood_zsh_suggestions=( '' ) _blood_zsh_buffers=( '' ) _blood_zsh_depths=( 0 )
  # The text that the glue or blood_suggest wrote last, and maybe the one before. It is set before or
  # with POSTDISPLAY, so ^C or a trap in between cannot make the text look like another plugin's.
  (( $+_blood_zsh_latest )) || typeset -ga _blood_zsh_latest=( '' )
  unset _blood_zsh_unloading
}

# Compares two strings: the last argument that equals the first one is the second.
_blood-zsh-same() { (( ${argv[(Ie)$1]} == 2 )) }

# Fails if another widget shows its own text after the buffer, as narrow-to-region does.
_blood-zsh-owns-display() {
  (( ! $#POSTDISPLAY || ${_blood_zsh_latest[(Ie)$POSTDISPLAY]} || ${_blood_zsh_suggestions[(Ie)$POSTDISPLAY]} ))
}

# Remembers what is on display now. Subscripts up to -1 drop the levels that have ended.
_blood-zsh-remember() {
  _blood_zsh_suggestions[ZLE_RECURSIVE+1,-1]=( "$POSTDISPLAY" )
  _blood_zsh_buffers[ZLE_RECURSIVE+1,-1]=( "$BUFFER" )
}

# Shows $1 after the buffer. Assigning only a new value avoids a leak in zsh 5.9.
_blood-zsh-show() {
  emulate -L zsh
  _blood-zsh-owns-display || return 0
  typeset -ga _blood_zsh_latest=( "$1" "$POSTDISPLAY" )
  _blood-zsh-same "$POSTDISPLAY" "$1" || POSTDISPLAY=$1
  _blood-zsh-remember
}

# Looks the buffer up in the history. ZSH_AUTOSUGGEST_HISTORY_IGNORE may use extended globbing.
_blood-zsh-fetch() {
  emulate -L zsh -o extended_glob
  _blood-zsh-owns-display || return 0
  # If no entry starts with a text, none starts with a longer one. HISTCMD changes with every new entry
  # as long as the line is the same one.
  local history=$HISTCMD:${HISTFILE-}:${ZSH_AUTOSUGGEST_HISTORY_IGNORE-} missing=${_blood_zsh_missing[1]-}
  if [[ -n $missing ]] && _blood-zsh-same "$history" "$_blood_zsh_missing[2]" &&
      _blood-zsh-same "$missing" "${BUFFER:0:$#missing}"; then
    _blood-zsh-show ''
  else
    (( $+builtins[blood_suggest] )) && blood_suggest
    case $? in
      0) ;;
      3) typeset -ga _blood_zsh_missing=( "$BUFFER" "$history" ) ;;
      *) _blood-zsh-show '' ;;
    esac
  fi
  _blood-zsh-remember
}

# Runs before every redraw.
_blood-zsh-redraw() {
  _blood-zsh-update
  _blood-zsh-highlight
  _blood-zsh-paint
}

# Highlights the line. How zsh reads a line depends on the user's options, so there is no `emulate`
# here. While a key waits, the line has no colours, because the old ones may not fit: ZLE stretches the
# last one over what is typed.
_blood-zsh-highlight() {
  if [[ $PENDING$KEYS_QUEUED_COUNT != 00 && $WIDGET != zle-line-finish ]]; then
    _blood-zsh-drop blood-zsh
  else
    [[ -z ${builtins[blood_highlight]-} ]] || blood_highlight || :
  fi
}

# Removes the regions marked with $1. Each assignment changes the number of entries, or zsh 5.9 leaks
# their memos.
_blood-zsh-drop() {
  emulate -L zsh
  local -a others=( "${(@)region_highlight:#* memo=$1}" )
  (( $#others == $#region_highlight )) || region_highlight=( "${(@)others}" )
}

# Brings the suggestion in line with the buffer.
_blood-zsh-update() {
  emulate -L zsh
  # A new level of recursive-edit starts with what the outer one shows.
  local shown=${_blood_zsh_suggestions[ZLE_RECURSIVE+1]-$_blood_zsh_suggestions[-1]}
  local made_for=${_blood_zsh_buffers[ZLE_RECURSIVE+1]-$_blood_zsh_buffers[-1]}
  local line=$made_for$shown
  if (( ISEARCHMATCH_ACTIVE )) || [[ -n ${_blood_zsh_completing-} ]]; then
    # Hide it without forgetting it: a cancelled search brings it back. In a completion menu, zsh would
    # draw it in the colour of typed text.
    _blood-zsh-owns-display && [[ -n $POSTDISPLAY ]] && POSTDISPLAY=
  elif (( ${ZSH_AUTOSUGGEST_CLEAR_WIDGETS[(Ie)$LASTWIDGET]} )); then
    # The line came from the history: wait for an edit.
    _blood-zsh-show ''
  elif (( (PENDING || KEYS_QUEUED_COUNT) && $#shown && ! $#POSTDISPLAY )); then
    # The key that ended a search or a menu is waiting. It must not get the suggestion that they hid.
    :
  elif (( $#BUFFER >= $#made_for )) && _blood-zsh-same "$BUFFER" "${line:0:$#BUFFER}"; then
    # The user typed into the suggestion, or changed nothing. The latter includes a line that started
    # out filled, as after `print -z`: the init hook remembered it.
    _blood-zsh-show "${line:$#BUFFER}"
  elif (( $+_blood_zsh_disabled || ! $#BUFFER || $#BUFFER > ${ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE:-$#BUFFER} )); then
    _blood-zsh-show ''
  elif (( PENDING || KEYS_QUEUED_COUNT )); then
    # The next key is already waiting, and could accept a suggestion that nobody has seen. As this
    # forgets the line, the redraw after the last key looks it up.
    _blood-zsh-show ''
    _blood_zsh_buffers[ZLE_RECURSIVE+1,-1]=( '' )
    _blood_zsh_suggestions[ZLE_RECURSIVE+1,-1]=( '' )
  else
    _blood-zsh-fetch
  fi
}

# Colours the suggestion.
_blood-zsh-paint() {
  emulate -L zsh
  local -i end=$(( $#BUFFER + $#POSTDISPLAY ))  # with FORCE_FLOAT, the sum itself would be `12.`
  _blood-zsh-drop blood-zsh-suggestion
  [[ -n $POSTDISPLAY ]] && _blood-zsh-owns-display &&
    region_highlight+=( "$#BUFFER $end $ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE memo=blood-zsh-suggestion" )
}

# Whether the display is still $1: the cursor, the length of the buffer, and all the text.
_blood-zsh-unchanged() {
  emulate -L zsh
  _blood-zsh-same "$1" "$CURSOR $#BUFFER $BUFFER$POSTDISPLAY"
}

# Runs the hook $1: the widget it had before, which is now $2 (or none), and the glue's own part, even
# if the original fails. The original runs outside `emulate`, under the user's own options. A shell error
# in it, such as a bad pattern, ends both: to go on would take an `always` block, and zsh forgets a ^C
# that arrives inside one. Before a redraw the glue comes first: plugins such as zsh-autocomplete save
# the display in this hook, to bring it back later.
_blood-zsh-hooked() {
  # If another plugin saves and replaces the hook before every prompt, wrappers can end up in a circle.
  [[ -z ${(M)${_blood_zsh_running-}:#*" $2 "*} ]] || return 0
  # Of several nested wrappers of one hook, only the outermost runs the glue's part.
  local _blood_zsh_nested=${(M)${_blood_zsh_running-}:#*-$1 *}
  local _blood_zsh_running="${_blood_zsh_running-} $2 "
  local _blood_zsh_drawn=
  [[ -n $_blood_zsh_nested ]] || _blood-zsh-remember-depth "$1"
  if [[ -z $_blood_zsh_nested && $1 == zle-line-pre-redraw ]]; then
    _blood-zsh-redraw
    _blood_zsh_drawn="$CURSOR ${#BUFFER} $BUFFER$POSTDISPLAY"
  fi
  if (( ${+widgets[$2]} )); then
    zle "$2" -f nolast -N -- "${@:3}"
  fi
  # The original may have unloaded the glue.
  if [[ -z $_blood_zsh_nested ]] && (( ${+functions[_blood-zsh-redraw]} )); then
    if [[ $1 == zle-line-pre-redraw ]]; then
      _blood-zsh-unchanged "$_blood_zsh_drawn" || _blood-zsh-redraw
    else
      _blood-zsh-show ''
      # After a line that zsh does not keep, as with HIST_IGNORE_SPACE, the next one has the same HISTCMD.
      typeset -ga _blood_zsh_missing=()
    fi
    [[ $1 != zle-line-finish ]] || () { local -h -r WIDGET=$1; _blood-zsh-highlight } "$1"
    [[ $1 != zle-line-pre-redraw || -z ${_blood_zsh_unloading+x} ]] || blood-zsh-unload
  fi
  return 0
}

# Counts the functions below the one that ZLE called for the hook $1, such as one that runs vared.
_blood-zsh-remember-depth() {
  emulate -L zsh
  _blood_zsh_depths[ZLE_RECURSIVE+1,-1]=( $(( $#funcstack - ${funcstack[(Ie)${widgets[$1]#user:}]} )) )
}

# Runs the widget $1, whose original is now the widget $2 (or none), so that it can accept the
# suggestion or, if it completes, hide it. The original runs outside `emulate`, under the user's own options.
_blood-zsh-accepting() {
  local _blood_zsh_action= _blood_zsh_original=$2 _blood_zsh_typed _blood_zsh_offer
  local _blood_zsh_completing=${(M)${widgets[$2]-}:#completion:*}
  local -i _blood_zsh_status=0
  _blood-zsh-before-accept "$1"
  shift 2
  [[ -z $_blood_zsh_original ]] || zle "$_blood_zsh_original" -- "$@" || _blood_zsh_status=$?
  # A trap may have unloaded the glue, for example while a completion menu was open.
  (( ! ${+functions[_blood-zsh-after-accept]} )) || _blood-zsh-after-accept
  return $_blood_zsh_status
}

# Decides what the widget $1 accepts, and appends the whole suggestion to the buffer for it.
_blood-zsh-before-accept() {
  emulate -L zsh
  local -i end=$#BUFFER level
  [[ $KEYMAP != vicmd ]] || (( end-- ))  # where the cursor cannot pass the last character
  if [[ $1 == autosuggest-* ]]; then
    _blood_zsh_action=${1#autosuggest-}
  elif [[ $1 == (send-break|push-input|push-line-or-edit) ]]; then
    # These can abandon the line before any hook could remove the suggestion. Inside recursive-edit
    # only that ends, unless a transient prompt runs one for the whole line.
    (( ZLE_RECURSIVE )) && [[ ${_blood_zsh_running-} != *'-zle-line-init '* ]] || _blood-zsh-show ''
    return 0
  elif ! _blood-zsh-same "$1" "$WIDGET" || (( MARK < 0 )) ||
      ! _blood-zsh-same "$funcstack[$#funcstack-${_blood_zsh_depths[ZLE_RECURSIVE+1]:-0}]" "$WIDGETFUNC"; then
    # Another widget, or a vi operator such as `d`, runs this one only to move the cursor. The last
    # test is for `zle WIDGET -w`, which changes $WIDGET: ZLE called some other function.
    return 0
  elif (( ${ZSH_AUTOSUGGEST_CLEAR_WIDGETS[(Ie)$1]} )); then
    return 0
  elif (( ${ZSH_AUTOSUGGEST_ACCEPT_WIDGETS[(Ie)$1]} )); then
    _blood_zsh_action=accept
  elif (( ${ZSH_AUTOSUGGEST_EXECUTE_WIDGETS[(Ie)$1]} )); then
    _blood_zsh_action=execute
  elif (( ${ZSH_AUTOSUGGEST_PARTIAL_ACCEPT_WIDGETS[(Ie)$1]} )); then
    _blood_zsh_action=partial
  fi
  if [[ $_blood_zsh_action == execute && $1 != accept-line ]]; then
    _blood_zsh_original=accept-line  # with or without a suggestion
  fi
  # Away from the end of the line, these widgets only move the cursor.
  [[ $_blood_zsh_action == accept ]] && (( CURSOR != end )) && _blood_zsh_action=
  # A suggestion made for another buffer is not what the user sees or wants. It may come from an inner
  # level: a widget can run recursive-edit and then accept.
  for (( level = $#_blood_zsh_buffers; level; level-- )); do
    _blood-zsh-same "$BUFFER" "$_blood_zsh_buffers[level]" &&
      _blood-zsh-same "$POSTDISPLAY" "$_blood_zsh_suggestions[level]" && break
  done
  [[ -n $_blood_zsh_action && -n $POSTDISPLAY ]] && (( level )) || { _blood_zsh_action=; return 0 }
  _blood_zsh_typed=$BUFFER _blood_zsh_offer=$POSTDISPLAY
  BUFFER+=$POSTDISPLAY
  _blood-zsh-show ''
}

# Moves to the end of an accepted line, or gives back what a partial accept did not reach.
_blood-zsh-after-accept() {
  emulate -L zsh
  local -i vicmd=0 end
  [[ $KEYMAP != vicmd ]] || vicmd=1
  end=$(( CURSOR + vicmd ))
  case $_blood_zsh_action in
    accept) CURSOR=$(( $#BUFFER - vicmd )) ;;
    partial)
      if (( end > $#_blood_zsh_typed )); then
        _blood_zsh_offer=${BUFFER:$end} BUFFER=${BUFFER:0:$end}
      else
        BUFFER=$_blood_zsh_typed
      fi
      _blood-zsh-show "$_blood_zsh_offer" ;;
  esac
}

_blood-zsh-clear() { _blood-zsh-show '' }
_blood-zsh-disable() { typeset -g _blood_zsh_disabled=; _blood-zsh-show '' }
_blood-zsh-enable() { unset _blood_zsh_disabled; [[ -z $BUFFER ]] || _blood-zsh-fetch }
_blood-zsh-toggle() { if (( $+_blood_zsh_disabled )); then _blood-zsh-enable; else _blood-zsh-disable; fi }
_blood-zsh-accept() { _blood-zsh-accepting autosuggest-accept '' }
_blood-zsh-execute() { _blood-zsh-accepting autosuggest-execute '' }

# Puts a wrapper around the widget $1, unless the widget is one already. Numbering the wrappers keeps
# nested ones from calling each other. The dot hides the saved original from plugins that wrap every
# widget: they would take it for one of ZLE's own if it is a copy of one.
_blood-zsh-wrap() {
  emulate -L zsh
  local bound original present=${widgets[$1]-}
  local -i n=0
  [[ -z ${(M)present:#user:_blood-zsh-bound-<->-"$1"} ]] || return 0
  while (( ++n )); do
    bound=_blood-zsh-bound-$n-$1 original=._blood-zsh-original-$n-$1
    (( $+functions[$bound] )) || break
    # A plugin may put the same function back before every prompt. That needs no new wrapper.
    [[ $present != builtin ]] && _blood-zsh-same "$present" "${widgets[$original]-}" && break
  done
  [[ -z $present ]] || zle -A -- $1 $original
  _blood-zsh-write-wrapper $bound
  zle -N -- $1 $bound
}

# Writes the function $1, a wrapper. `&& :` passes a failure on without letting err_exit end the shell.
_blood-zsh-write-wrapper() {
  emulate -L zsh -o no_aliases
  local widget=${1#_blood-zsh-bound-<->-} original=.${1/bound/original} run=_blood-zsh-accepting
  [[ $widget != zle-line-* ]] || run=_blood-zsh-hooked
  functions[$1]="$run ${(q)widget} ${(q)original} \"\$@\" && :"
}

# Wraps ZLE's hooks, whether or not they exist, and the widgets that can accept a suggestion, show a
# completion menu, or abandon the line. It runs before every prompt because other plugins may replace
# or wrap them later. add-zle-hook-widget cannot do this job: it recurses without end if a widget
# wraps the dispatcher that it installs.
_blood-zsh-bind() {
  emulate -L zsh
  local widget
  for widget in zle-line-init zle-line-pre-redraw zle-line-finish; do
    _blood-zsh-wrap $widget
  done
  # In a menu, zsh treats keys bound to completion widgets differently from other widgets. So those
  # that only list stay as they are, and so do compinit's special ones, whose names start with `_`.
  for widget in ${${(k)widgets}:#[._]*}; do
    [[ ${widgets[$widget]-} != completion:*(complete|menu)*:* ]] || _blood-zsh-wrap $widget
  done
  for widget in send-break push-input push-line-or-edit $ZSH_AUTOSUGGEST_ACCEPT_WIDGETS $ZSH_AUTOSUGGEST_EXECUTE_WIDGETS \
      $ZSH_AUTOSUGGEST_PARTIAL_ACCEPT_WIDGETS; do
    (( ! $+widgets[$widget] )) || _blood-zsh-wrap $widget
  done
}

# Unwraps the widgets. A wrapper that something else may still call stays, and only runs the original.
_blood-zsh-unbind() {
  emulate -L zsh -o no_aliases
  local bound original widget call
  local -a unwrapped in_use
  for bound in ${(M)${(k)functions}:#_blood-zsh-bound-<->-*}; do
    widget=${bound#_blood-zsh-bound-<->-} original=.${bound/bound/original}
    call="(( ! \${+widgets[${(q)original}]} )) || zle ${(q)original}"
    if [[ $widget == zle-line-* ]]; then
      # As in _blood-zsh-hooked.
      functions[$bound]="[[ -z \${(M)\${_blood_zsh_running-}:#*' $original '*} ]] || return 0
        local _blood_zsh_running=\"\${_blood_zsh_running-} $original \"
        $call -f nolast -N -- \"\$@\" && :"
    else
      functions[$bound]="$call -- \"\$@\" && :"
    fi
    _blood-zsh-same "${widgets[$widget]-}" user:$bound || continue
    if (( $+widgets[$original] )); then zle -A -- $original $widget; else zle -D -- $widget; fi
    unwrapped+=( $bound )
  done
  # One widget at a time: if a key is bound to a deleted widget, zsh 5.9 crashes when it searches
  # $widgets by value.
  for widget in ${(k)widgets}; do
    in_use+=( ${${(M)widgets[$widget]:#user:_blood-zsh-bound-*}#user:} )
  done
  for bound in ${unwrapped:|in_use}; do
    original=.${bound/bound/original}
    (( ! $+widgets[$original] )) || zle -D -- $original
    unfunction -- $bound
  done
}

# Leaves the module_path entry and the ZSH_AUTOSUGGEST_* settings. ZLE's parameters are writable only
# inside a widget, so while ZLE is active the work runs as one; that also makes unloading from a trap
# or a `zle -F` handler work. A trap in the middle of the redraw hook only leaves a note for the hook.
blood-zsh-unload() {
  emulate -L zsh -o no_aliases
  if [[ ${_blood_zsh_running-} == *'-zle-line-pre-redraw '* && -z ${_blood_zsh_unloading+x} ]]; then
    typeset -g _blood_zsh_unloading=
    return 0
  fi
  if zle; then
    zle -N _blood-zsh-stop
    zle _blood-zsh-stop
    zle -D _blood-zsh-stop
  else
    _blood-zsh-stop
  fi
  if [[ ${functions[_zsh_highlight]-} == *_blood-zsh-highlight* ]]; then
    functions[_zsh_highlight]=$_blood_zsh_stand_in
  fi
  unfunction ${${(M)${(k)functions}:#_blood-zsh-*}:#_blood-zsh-bound-*} blood-zsh-unload
  # An empty one stays if another plugin counts on it.
  [[ -n $_blood_zsh_stand_in || -n ${(M)functions:#*_zsh_highlight*} ]] || unfunction _zsh_highlight
  unset _blood_zsh_{suggestions,buffers,depths,latest,missing,disabled,unloading,stand_in}
}

_blood-zsh-stop() {
  emulate -L zsh
  if zle; then
    _blood-zsh-show ''
    _blood-zsh-paint
  fi
  add-zsh-hook -d precmd _blood-zsh-bind
  zle -D autosuggest-{clear,fetch,enable,disable,toggle,accept,execute}
  _blood-zsh-unbind
  zmodload -u blood_zsh
}

# Hides the suggestion if a widget that moves through the history is about to draw the line itself.
_blood-zsh-hide-for-history() {
  emulate -L zsh
  if (( ${ZSH_AUTOSUGGEST_CLEAR_WIDGETS[(Ie)$WIDGET]} )); then
    _blood-zsh-show ''
    _blood-zsh-drop blood-zsh-suggestion
  fi
}

() {
  emulate -L zsh
  # `emulate -c` makes the function keep zsh's own options whatever its caller sets.
  emulate zsh -c 'autoload -Uz add-zsh-hook'
  local name
  for name in clear fetch enable disable toggle accept execute; do
    zle -N autosuggest-$name _blood-zsh-$name
  done
  # Wrappers that an earlier unload had to leave behind work again.
  for name in ${(M)${(k)functions}:#_blood-zsh-bound-<->-*}; do
    _blood-zsh-write-wrapper $name
  done
  add-zsh-hook precmd _blood-zsh-bind
  # Plugins such as zsh-history-substring-search call _zsh_highlight before they redraw the line
  # themselves, and some bring a stand-in if there is none.
  [[ ${functions[_zsh_highlight]-} == *_blood-zsh-highlight* ]] ||
    typeset -g _blood_zsh_stand_in=${functions[_zsh_highlight]-}
  _zsh_highlight() { _blood-zsh-hide-for-history; _blood-zsh-highlight }
  # A plugin manager may load this file while a prompt already waits.
  ! zle || _blood-zsh-bind
}
