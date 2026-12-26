# blood-zsh: the ZLE glue. Source this file to start; run `blood-zsh-unload` to stop.
() {
  emulate -L zsh
  (( ${module_path[(Ie)$1]} )) || module_path+=("$1")
  zmodload zsh/zle blood_zsh
} "${${(%):-%x}:A:h:h}/build" || return

# Runs before every redraw. Skips a builtin that was unloaded or disabled.
_blood-zsh-redraw() {
  emulate -L zsh
  (( $+builtins[blood_suggest] )) && blood_suggest
  (( $+builtins[blood_highlight] )) && blood_highlight
  return 0
}

# Keeps the suggestion off the accepted line.
_blood-zsh-finish() { POSTDISPLAY= }

blood-zsh-unload() {
  emulate -L zsh
  add-zle-hook-widget -d line-pre-redraw _blood-zsh-redraw
  add-zle-hook-widget -d line-finish _blood-zsh-finish
  zle -D _blood-zsh-redraw _blood-zsh-finish
  zmodload -u blood_zsh
  unfunction _blood-zsh-redraw _blood-zsh-finish blood-zsh-unload
}

() {
  emulate -L zsh
  # `emulate -c` makes the function keep zsh's own options whatever its caller sets.
  emulate zsh -c 'autoload -Uz add-zle-hook-widget'
  add-zle-hook-widget line-pre-redraw _blood-zsh-redraw
  add-zle-hook-widget line-finish _blood-zsh-finish
}
