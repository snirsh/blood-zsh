# blood-zsh: the ZLE glue. Source this file to start; run `blood-zsh-unload` to stop.
() { (( ${module_path[(Ie)$1]} )) || module_path+=("$1") } "${${(%):-%x}:A:h:h}/build"
zmodload blood_zsh || return
autoload -Uz add-zle-hook-widget

# Runs before every redraw, and stays quiet if the module was unloaded underneath it.
_blood-zsh-redraw() {
  emulate -L zsh
  (( $+builtins[blood_suggest] )) || return 0
  blood_suggest
  blood_highlight
  return 0
}

# Keeps the suggestion off the accepted line.
_blood-zsh-finish() { POSTDISPLAY= }

blood-zsh-unload() {
  add-zle-hook-widget -d line-pre-redraw _blood-zsh-redraw
  add-zle-hook-widget -d line-finish _blood-zsh-finish
  zle -D _blood-zsh-redraw _blood-zsh-finish
  zmodload -u blood_zsh
  unfunction _blood-zsh-redraw _blood-zsh-finish blood-zsh-unload
}

add-zle-hook-widget line-pre-redraw _blood-zsh-redraw
add-zle-hook-widget line-finish _blood-zsh-finish
