# What the fuzzer's lines refer to: aliases, functions, parameters, directories. fuzz.py sources it
# after live.zsh. In: $CF_WORLD, a prepared directory; $CF_SETUP, the settings of the batch.
# Everything here would leave the file RAN if it were run, which no highlighter may do.
builtin cd -q -- $CF_WORLD
hash -d D=$CF_WORLD/dir
cdpath=( $CF_WORLD/cdpath )
path=( $CF_WORLD/bin /usr/bin /bin )
hash hashedcmd=/nonexistent/hashedcmd

# Before the aliases, which would change what these lines mean.
myfunc() { : > $CF_WORLD/RAN }
nice() { : > $CF_WORLD/RAN }
f.txt() { : > $CF_WORLD/RAN }
autoload -Uz notloaded

alias ll='ls -l' la='ll -a' g=git x='echo && ls; >' empty='' one=two two=one self='self -v'
alias bad=nosuchcmd semi=$'echo a;\necho b' red='>' cmt=$'# foo\npwd' sub='echo $(ls)' env2='env -i'
alias sudo_u='sudo -u' tod=/ quo="echo 'a b" brace='{ ls' ']=cat' 'é=ls' run=': > RAN;'
alias -g G='| grep' GG=foo 'dir/file=word'
alias -s txt=cat zip=nosuchcmd
aliases[k=v]='ls'

typeset -g scalar=ls phrase='ls -l' nothing= number=42 pathlike=$CF_WORLD/dir tilde='~D/file' star='*'
typeset -g word=if brace='{' ali=ll glob=GG danger='$(: > RAN)' tick='`: > RAN`' assign='a=b' paren='()' hist='^a^b'
typeset -ga arr=( sudo -u root ) arr0=( ) arre=( '' ls ) pre=( command '' )
typeset -gA assoc=( key ls other cat )
typeset -gi int=7
ZSH_HIGHLIGHT_DIRS_BLACKLIST=( $CF_WORLD/dir/black )

eval "$CF_SETUP"
print -n done > $CF_HOME/finished
