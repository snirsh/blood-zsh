"""The fixed batches of fuzz.py, for what random lines rarely or never have: every style with and without
the user's own colours, every option of every precommand, settings, and what ZLE highlights itself."""

import re
import string
from typing import NamedTuple

import live


class Batch(NamedTuple):
    name: str
    lines: tuple = ("ls",)
    setup: str = ""  # zsh code to run first, in the world of world.zsh
    before: str = ""  # what the user has entered already
    styles: list = None  # those the user has set; None: all but the separators
    locale: str = ""
    shows: bool = True  # whether the original paints anything; None: on most lines
    all_styles: bool = False  # whether the lines show every style
    keys: tuple = ()  # to press, each entry on a new line, so that ZLE highlights something itself


# The original gives the first two to nothing, and the last to a program in the current directory. These
# shells may run none, so they do not take any file for one.
UNUSED = ["hashed-command", "command-substitution", "arg0"]

# Together these show all the others, in the directory `dir`.
STYLES = (
    "a=b sudo -u x mytool --foo ../dir/file G *; if myfunc; then ll <(ls ) 'a''b' $'\\n' 'a'; fi # note",
    "nosuchcmd {fd}>plain 2>&1 $(ls ); a.txt \"$x \\$ $(ls )\"; target; !! `ls ` $((1 + $(ls))); GG",
    "ls ../dir/fi", "echo 'a", 'echo "a', "echo $'a", "echo `a b",
)

# The region, pasted text, a match in the history, and the slash that a completion may take back.
KEYS = (b"echo a b\0\x02\x02", b"echo \x1b[200~a b\x1b[201~", b"\x12fou", b"echo di\t")
VI_KEYS = (b"echo a b\x1bvh", "echo éééé b\x1bhvhh".encode(), b"echo a\x16\nls b\x1bhVk",
           "echo ééééé\x16\nls b\x16\nls c\x1bkV".encode())
# A search ends before ^X g can look, so this looks when it does.
SEARCH = "print -s 'echo é found'; zle-isearch-exit() { cf-dump-regions $CF_HOME/regions }; zle -N zle-isearch-exit"

BATCHES = [
    Batch("words", (
        "echo $? $* $@ $# $$ $! $- x", "echo $^* $~? $=*", "echo =(ls 'a'", "echo {1+}>plain x", "echo {12}>plain x",
        "$1 x", "$10 x", "ls dir/sub/../black/x", "ls dir/black/../sub", ".txt x", "dir/.txt x",
        "é=1 ls", "aé=1 ls", "€=1 ls", "a€=1 ls", "漢=1 ls")),
    Batch("deep", (
        "echo " + "$(echo a " * 20 + "b" + ")" * 20, "echo " + "$(echo a " * 20,
        "echo " + "$((1 + " * 12 + "1" + "))" * 12)),
    Batch("long", ("echo $(ls) " + "dir/file 'a b' " * 100, "echo " + "$((1 + 2)) " * 60)),
    Batch("cdpath", ("ls usr", "ls target", "ls /target", "target", "/target"),
          "cdpath=( '' $CF_WORLD/cdpath ); setopt autocd"),
    Batch("comments", ("ls % a", "ls # a", "% a"), "histchars='!^%'; setopt interactivecomments"),
    Batch("one histchar", ("ls # a", "@! a", "!! a", "^a^b"), "histchars=@; setopt interactivecomments"),
    Batch("disabled", ("ll x", "echo x", "myfunc x", "if ls", "a.txt x", "ls GG"),
          "disable -a ll 'GG'; disable echo; disable -f myfunc; disable -r if; disable -s txt"),
    Batch("no functions with two names", ("f () ls", "f g () ls", "() ls"), "setopt nomultifuncdef"),
    Batch("parameters", ("$low x", "$up x", "$left x", "$right x", "$hex x", "$zsh_scheduled_events x", "$langinfo x"),
          "typeset -l low=LS; typeset -u up=ls; typeset -L3 left=ls; typeset -R3 right=ls; typeset -i16 hex=255"),
    Batch("split parameters", ("$first x", "$last x", "$both x", "$phrase x"),
          "setopt shwordsplit; IFS=:; first=:ls last=ls: both=ls::-l"),
    Batch("C locale", ("é=1 ls", "aé=1 ls", "é x", "ls é.txt é.t", "echo \"é$scalar\" 'é' *", "echo $'é\\n' `é`"), locale="C"),
    Batch("limit", ("ls éééééé'", "' ls é", "é' ls"), "ZSH_HIGHLIGHT_MAXLENGTH=10", "echo 'a b c d e f",
          locale="en_US.UTF-8"),
    Batch("above the limit", ("ls éééééééé", "ls foo bar "), "ZSH_HIGHLIGHT_MAXLENGTH=10", shows=False),
    Batch("a limit of nothing", ("ls foo",), "ZSH_HIGHLIGHT_MAXLENGTH="),
    Batch("a limit that is no number", ("ls foo",), "ZSH_HIGHLIGHT_MAXLENGTH=off", shows=False),
    Batch("bytes and characters before", ("é' foo \"$scalar\"", "→' ls", "'; ls"), before="echo 'à→😀 $x"),
    Batch("select", ("ls foo",), before="select i in a b; do break; done", shows=False),
    Batch("vared", ("ls foo",), before="vared scalar", shows=False),
    Batch("keys", setup=SEARCH, keys=(*KEYS, b"echo a b\x01\0\x06\x06", b"echo a b\x15\x19")),
    Batch("keys with other colours", keys=KEYS,
          setup=f"{SEARCH}; zle_highlight=( region:fg=1 paste:fg=2 isearch:fg=3 suffix:fg=4 )"),
    Batch("vi keys", setup="bindkey -v", keys=VI_KEYS),
    Batch("vi keys on a continued line", setup="bindkey -v", before="{ echo é", keys=VI_KEYS),
]


def style_batches():
    """STYLES with some styles set by the user. The others look as they do by default, or like another one."""
    setup = "cd dir; setopt autocd rcquotes interactivecomments"
    choices = [[], live.STYLES]
    # For any two styles, one of these has only the first.
    for bit in range(len(live.STYLES).bit_length()):
        for value in (0, 1):
            choices.append([name for at, name in enumerate(live.STYLES) if at >> bit & 1 == value])
    return [Batch(f"styles {at}", STYLES, setup, styles=choice, all_styles=choice == live.STYLES)
            for at, choice in enumerate(choices)]


def precommand_batches(plugins):
    """Every precommand with each letter as an option, before a word and before a letter that takes one as its
    argument, and with something attached to each option that the original knows."""
    source = (plugins / "zsh-syntax-highlighting/highlighters/main/main-highlighter.zsh").read_text()
    table = re.search(r"\n  precommand_options=\(\n(.*?)\n  \)\n", source, re.S)[1]
    options = dict(re.findall(r"^    '(\S+)' '?([\w:]*)", table, re.M))
    commands = []
    for name, letters in options.items():
        with_argument = letters.partition(":")[0]
        for letter in string.ascii_letters:
            commands.append(f"{name} -{letter} x ls")
            if with_argument:
                commands.append(f"{name} -{letter}{with_argument[-1]} x ls")
        commands += [f"{name} -{letter}x ls" for letter in letters if letter != ":"]
    lines = ["; ".join(commands[at:at + 12]) for at in range(0, len(commands), 12)]
    setup = "hash " + " ".join(f"{name}=/nonexistent/{name}" for name in options if name != "-")
    return [Batch(f"precommands {at}", tuple(lines[at::4]), setup) for at in range(4)]


def batches(plugins):
    return BATCHES + style_batches() + precommand_batches(plugins)
