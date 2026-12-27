#!/usr/bin/env python3
"""Draw docs/assets/demo-{light,dark}.svg, the README's picture of a shell with the module.

Usage: demo.py OUT_DIR, after scripts/build.sh

Types the lines below into a real zsh and draws what the module put into region_highlight and
POSTDISPLAY. Only the prompt, the cursor and the shades of the terminal's colours are made up here.
"""
import sys
from html import escape
from itertools import groupby
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent.parent / "tests/pty")]
from charts import CH, Sheet
from zle_test import Shell

LINES = [
    'for f in *.md; do echo "$f: $(wc -l < $f) lines"; done',
    "grep -rn 'TODO' src/ | sort > notes.txt",
    "gti push origin main",
    "git com",
]
HISTORY = 'git commit -m "Fix the login page"\n'

# Red to blue are the inks that Blood's theme (pkg/ui/tokens/theme.blood) has for these ANSI colours.
ANSI = {
    "dark": {"red": "#e8605b", "green": "#7ccd8e", "yellow": "#e0ae57", "blue": "#93baed",
             "magenta": "#d8a3dc", "cyan": "#74c8cd", "8": "#8a8a8a"},
    "light": {"red": "#c52b30", "green": "#206b38", "yellow": "#7e4f04", "blue": "#215da5",
              "magenta": "#7d3f86", "cyan": "#0c666e", "8": "#73787f"},
}


def looks(text, highlights):
    """The look of each character. As in ZLE, a colour replaces what is below, and the rest adds up."""
    found = [{} for _ in text]
    for row in filter(None, highlights.split("\n")):
        start, end, spec, *_ = row.split(" ")
        parts = [part for part in spec.split(",") if part != "none"]
        colour = next((part[3:] for part in parts if part.startswith("fg=")), None)
        for i in range(int(start), min(int(end), len(text))):
            found[i] = {**(found[i] if colour is None else {"fg": colour}),
                        **{part: True for part in parts if not part.startswith("fg=")}}
    return found


def shell_lines():
    with Shell(history=HISTORY) as shell:
        (shell.work / "src").mkdir()
        (shell.work / "notes.txt").touch()
        for line in LINES:
            shell.send(b"\x15" + line.encode())
            state = {name: value.decode() for name, value in shell.state().items() if name != "past"}
            text = state["buffer"] + state["postdisplay"]
            yield text, looks(text, state["highlights"]), int(state["cursor"])


def draw(lines, theme):
    size, leading = 16, 30
    s = Sheet(600, theme)
    left, y = 20, 34
    for text, look, cursor in lines:
        s.text(left, y, "%", size, "red_text")
        at = lambda i: left + (i + 2) * size * CH
        if text == lines[-1][0]:
            s.rect(at(cursor), y - size * 0.95, size * CH, size * 1.3, s.color["ink"])
            look = [*look[:cursor], {"cursor": True}, *look[cursor + 1:]]
        for one, run in groupby(range(len(text)), look.__getitem__):
            run = list(run)
            fill = ANSI[theme][one["fg"]] if "fg" in one else s.color["ground" if "cursor" in one else "ink"]
            style = (' font-weight="700"' if "bold" in one else "") + (
                ' text-decoration="underline"' if "underline" in one else "")
            s.parts.append(f'<text x="{at(run[0]):.1f}" y="{y}" font-size="{size}" fill="{fill}" '
                           f'xml:space="preserve"{style}>{escape(text[run[0]:run[-1] + 1])}</text>')
        y += leading
    return s.svg(y - 10, "blood-zsh in a shell", "\n".join(text for text, *_ in lines))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    shown = list(shell_lines())
    for theme in ANSI:
        (Path(sys.argv[1]) / f"demo-{theme}.svg").write_text(draw(shown, theme))
