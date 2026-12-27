# blood-zsh: source this file to start; run `blood-zsh-unload` to stop.
#
# This loads the ZLE glue under zsh's own options and without aliases. They change how zsh reads a file,
# and an alias such as `-h` from the README of bat would end up in the functions. For the same reason,
# most words here are quoted.
function _blood-zsh-load {
  'builtin' 'emulate' '-L' 'zsh' '-o' 'no_aliases'
  'builtin' 'unfunction' '_blood-zsh-load'
  'builtin' 'source' "$1"
}
_blood-zsh-load "${${(%):-%x}:A:h}/glue.zsh"
