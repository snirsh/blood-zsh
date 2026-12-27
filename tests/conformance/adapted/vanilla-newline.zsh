# Adapted: zsh runs the original's PREBUFFER, `echo foo; echo bar`, at its first newline, so no live
# ZLE ever has it. Inside `{` it waits for more, and the highlights of BUFFER are the same.
PREBUFFER=$'{ echo foo; echo bar\n\n\n'
BUFFER=' echo baz; echo qux'

expected_region_highlight=(
  "2 5 builtin" # echo
  "7 9 default" # baz
  "10 10 commandseparator" # semicolon
  "12 15 builtin" # echo
  "17 19 default" # qux
)
