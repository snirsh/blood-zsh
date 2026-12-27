# Adapted: a live ZLE turns REGION_ACTIVE=2 into 1 (set_region_active in zle_params.c), so the case
# uses the widget that selects whole lines. It puts MARK at CURSOR, hence the order.
BUFFER=$'foo foo\nbar bar'
CURSOR=4
zle visual-line-mode
MARK=12

expected_region_highlight=(
  "1 3 unknown-token" # foo
  "5 7 default" # foo
  "8 8 commandseparator" # \n
  "9 11 unknown-token" # bar
  "13 15 default" # bar
  "1 15 standout" # foo foo\nbar bar
)
