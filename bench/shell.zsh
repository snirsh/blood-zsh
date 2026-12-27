# Sourced in every benchmarked shell, before the plugin under test. bench.py holds the other ends of
# the two FIFOs.
PS1='> ' HISTSIZE=1000000 SAVEHIST=0
unset HISTFILE
fc -R $ZDOTDIR/history
bindkey -e
zmodload zsh/datetime zsh/system zsh/parameter zsh/zleparameter
cd $HOME/project
exec {_bench_in}<>$ZDOTDIR/probe {_bench_out}<>$ZDOTDIR/reply

# ZLE calls this when bench.py has written to the probe, but only once no key waits and the screen is
# drawn (raw_getbyte in zle_main.c). So the time is when the shell was done with the last key.
_bench-idle() {
  local now=$EPOCHREALTIME REPLY
  sysread -s 1 -i $1 REPLY
  print -ru $_bench_out -- "idle $now ${_ZSH_AUTOSUGGEST_ASYNC_FD:+pending}"
}

# The names start with `_` because the plugins do not wrap such widgets.
# ^X^N starts a new prompt, as after a command, but runs nothing.
_bench-next() { BUFFER= POSTDISPLAY=; zle accept-line }
# ^X^D reports what is on display, so that bench.py can check that the plugin works.
_bench-state() { print -ru $_bench_out -- "state $#region_highlight ${(qqqq)BUFFER} ${(qqqq)POSTDISPLAY}" }
zle -N _bench-next
zle -N _bench-state
bindkey '^X^N' _bench-next '^X^D' _bench-state

source $ZDOTDIR/plugin.zsh

# In its asynchronous mode, zsh-autosuggestions receives the suggestion in this function and draws it.
if (( $+ZSH_AUTOSUGGEST_USE_ASYNC )); then
  functions[_bench-original-response]=$functions[_zsh_autosuggest_async_response]
  _zsh_autosuggest_async_response() {
    _bench-original-response "$@"
    print -ru $_bench_out -- "drawn $EPOCHREALTIME"
  }
fi

zle -F $_bench_in _bench-idle
print -ru $_bench_out -- ready
