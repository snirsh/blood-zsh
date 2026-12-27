#!/usr/bin/env -S python3 -I
"""Compares blood-zsh with the original on fixed and on random shell-like lines, in a live ZLE.

Every batch gets a pair of new shells with the same aliases, functions, parameters and files
(world.zsh). First come the batches of fixed.py, each with settings of its own, then those with random
lines and options. Lines are loaded as whole buffers, and some also typed.

A line differs if any character ends up different: its last style (every style has a colour of its
own), or its look under the default styles, merged the way zle_refresh.c does. Regions that differ but
show nowhere are only counted. The first few differing lines are shrunk. The same seed gives the same
lines. Nothing a line names may run: the shells cannot execute any file but zsh, and everything the
shell itself could run leaves a file behind. Run through scripts/conformance.sh.

In a few cases the original is wrong and blood-zsh differs on purpose; docs/architecture.md lists them.
`comparable` keeps those out. Two rare ones can still show up under other seeds: the original takes a
quoted global alias for an alias if the line has it without quotes, too, and it uses the options of a
precommand inside `$(...)` for the one around it.
"""

import argparse
import collections
import concurrent.futures
import itertools
import pathlib
import random
import re
import shlex
import shutil
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fixed
import grammar
import live

# The options that the original asks for, those of zsh's lexer, and those that `emulate -L zsh` keeps.
RELEVANT = ("interactivecomments autocd ignorebraces ignoreclosebraces rcquotes pathdirs nomultios shwordsplit noequals "
            "nomultifuncdef globassign cshjunkiequotes shglob kshglob noshortloops shortrepeat noaliases posixaliases "
            "nobanghist nocaseglob casepaths nomultibyte markdirs extendedglob ksharrays").split()
OTHER = ("nullglob cshnullglob nonomatch noglob globdots globsubst rcexpandparam magicequalsubst braceccl numericglobsort "
         "kshtypeset cbases octalzeroes posixidentifiers posixstrings noshortloops nobareglobqual nobadpattern "
         "chaselinks chasedots histsubstpattern bashrematch globstarshort nofunctionargzero noevallineno "
         "completealiases combiningchars promptsubst nohashcmds nohashdirs warncreateglobal typesetsilent pushdsilent").split()


# First lines of a command that goes on. zsh runs none of them, so BUFFER gets them as its PREBUFFER.
UNFINISHED = ("{ echo foo; echo bar", "echo 'a b", 'echo "a $scalar', "echo \\", "sudo \\", "if true; then", "if true", "for i in a b; do",
              "echo $(ls", "echo `ls", "( ls", "a=( x", "[[ -n x &&", "while true", "ls |", "true &&", "f() {", "case x in", "cat <(ls",
              "{ noglob echo \\", "echo $((1 +", "echo >\\", "repeat 3", "{ ls }; {")


def make_world(world):
    shutil.rmtree(world, ignore_errors=True)
    for name in ("dir/sub", "dir/black/x", "cdpath/target", "bin/sub"):
        (world / name).mkdir(parents=True)
    for name in ("dir/file", "dir/.hidden", "dir/plain", "plain", "two words", "2", "*", "-n", "é.txt", "$foo", "a=b", "README.txt", ";", "x.txt"):
        (world / name).write_text("")
    for name in ("dir/script", "bin/mytool", "bin/doas", "bin/sub/tool", "bin/run-me"):
        (world / name).write_text(f"#!/bin/zsh -f\n: > {world}/RAN\n")
        (world / name).chmod(0o755)
    (world / "broken").symlink_to("/nonexistent")
    (world / "link").symlink_to("dir")


def contents(world):
    return sorted(str(path.relative_to(world)) for path in world.rglob("*"))


def default_look(plugins):
    """Style name -> (has a colour, attributes) under the original's defaults and fallbacks."""
    source = (plugins / "zsh-syntax-highlighting/highlighters/main/main-highlighter.zsh").read_text()
    specs = dict(re.findall(r"^: \$\{ZSH_HIGHLIGHT_STYLES\[([^\]]+)\]:=(.*)\}$", source, re.M))
    looks = {}
    for name in live.STYLES:
        style = name
        while style not in specs:
            parent = re.sub(r"-(unclosed|quoted|unquoted)$", "", style)
            parent = {"path_prefix": "path"}.get(style, parent if parent != style else "arg0")
            if style == "arithmetic-expansion":  # no default, no fallback: it does not show
                parent = "default"
            style = parent
        parts = [part for part in specs[style].split(",") if part and part != "none"]
        looks[name] = any("=" in part for part in parts), frozenset(parts)
    return looks


def painted(regions, length, looks):
    """For every character: its last style, and its merged look (zle_refresh.c: colours replace all)."""
    last, look = [""] * length, [frozenset()] * length
    for start, end, style in regions:
        coloured, attributes = looks.get(style, (False, frozenset((style,))))
        for at in range(max(start, 0), min(end, length)):
            last[at] = style
            look[at] = attributes if coloured else look[at] | attributes
    return last, look


def comparable(line, options):
    """Whether the original keeps its place in the line. It counts bytes, characters and the escaped
    newlines that zsh removes in one number."""
    return line.isascii() or "\\\n" not in line and "nomultibyte" not in options


def difference(line, before, one, other, looks):
    """How two results differ: None, "regions" (nothing a user can see), "look", "style" or who failed."""
    if isinstance(one, str) or isinstance(other, str):  # the same failure on both sides proves nothing
        return f"both {one}" if one == other else "failure"
    if before or re.search(r"[`(]|\\\n", line):  # the original looks for `/` at the wrong place in these
        one, other = ([region for region in side if not region[2].endswith("_pathseparator")] for side in (one, other))
    if one == other:
        return None
    # The original goes one character past the end after an unclosed `"...\\`. That is not in the line.
    (last, look), (other_last, other_look) = painted(one, len(line), looks), painted(other, len(line), looks)
    return "look" if look != other_look else "style" if last != other_last else "regions"


class Side:
    """One implementation. Runs lines in a shell that it replaces when the shell dies or hangs."""

    def __init__(self, impl, plugins, tmp, env, before):
        self.impl, self.plugins, self.tmp, self.env, self.before = impl, plugins, tmp, env, before
        self.shell = None

    def start(self):
        self.shell = live.LiveShell(self.impl, self.plugins, self.tmp, self.env, may_exec=False)
        self.shell.command(f"source {shlex.quote(str(live.HERE / 'world.zsh'))}")
        if self.before:
            self.shell.enter(self.before)

    def close(self):
        if self.shell:
            self.shell.close()
            self.shell = None

    def begin(self, lines):
        if not self.shell:
            self.start()
        self.lines = lines
        (self.shell.home / "lines").write_bytes("\0".join(lines).encode())
        for name in ("finished", "at"):
            (self.shell.home / name).unlink(missing_ok=True)
        self.shell.send(b"\x18f")

    def end(self, patience=5):
        """The results for begin(): per line its regions or what went wrong, stderr, and seconds."""
        shell, count, problem = self.shell, len(self.lines), None
        at, since = "", time.monotonic()
        try:
            while shell.read("finished") != "done":
                shell.pump(0.005)
                if shell.read("at") != at:
                    at, since = shell.read("at"), time.monotonic()
                elif time.monotonic() - since > patience:
                    raise live.Hung(at)
            problem = None if shell.read("at") == "all" else "aborted"
        except (live.Died, live.Hung) as caught:
            problem = "died" if isinstance(caught, live.Died) else "hung"
        results = [live.regions(record, self.impl) for record in live.records(shell.read("regions"))]
        errors = [""] * count
        for number, text in re.findall(r"\x01(\d+)\x02([^\x01]*)", shell.read("stderr")):
            errors[int(number) - 1] = text
        times = [float(one) for one in shell.read("times").split()] or [0.0] * len(results)
        if not problem and len(results) != count:
            raise AssertionError(f"{self.impl}: {len(results)} results for {count} lines; {shell.output[-300:]!r}")
        if problem:  # the line after the last result is to blame; go on behind it
            self.close()
            results, rest = results[:count] + [problem], self.lines[len(results) + 1:]
            times = [0.0] * len(results)
            if rest:
                self.begin(rest)
                more, more_errors, more_times = self.end(patience)
                errors = errors[:len(results)] + more_errors
                results, times = results + more, times + more_times
        return results, errors, times


def compare(sides, lines, patience=5):
    for side in sides:
        side.begin(lines)
    return [side.end(patience) for side in sides]


def shrink(sides, line, kind, differs):
    """The shortest line found that still differs in the same way."""
    size = max(1, len(line) // 2)
    while size:
        shorter = [line[:at] + line[at + size:] for at in range(0, len(line), max(1, size // 2)) if line[:at] + line[at + size:]]
        shorter = list(dict.fromkeys(shorter))
        if shorter:
            one, other = (result[0] for result in compare(sides, shorter))
            found = next((text for text, a, b in zip(shorter, one, other) if differs(text, a, b) == kind), None)
            if found is not None:
                line, size = found, min(size, max(1, len(found) // 2))
                continue
        size //= 2
    return line


def press(side, keys, silence=0.06):
    """The buffer that the keys lead to, and what ZLE has painted by itself once it prints nothing more."""
    shell = side.shell
    (shell.home / "regions").unlink(missing_ok=True)
    shell.send(keys)
    seen = -1
    while seen != len(shell.output):
        seen = len(shell.output)
        shell.pump(silence)
    shell.finished(b"\x18g")
    return shell.read("buffer"), live.regions(live.records(shell.read("regions"))[0], side.impl)


def type_line(side, line):
    """What press() gives for the keys of the line, instead of a whole buffer."""
    # ^V quotes the control characters: a newline must not accept the line, nor a tab complete it.
    buffer, regions = press(side, b"".join(b"\x16" + key.encode() if key < " " else key.encode() for key in line))
    return regions if buffer == line else "other buffer"


def random_batch(number, options):
    choose = random.Random(f"{options.seed}/{number}")
    names = []
    if number:  # the first batch has zsh's defaults
        names += choose.sample(RELEVANT, choose.choice((0, 1, 1, 2, 3, 5)))
        names += choose.sample(OTHER, choose.choice((0, 0, 0, 1, 2)))
    styles = live.STYLES if choose.random() < 0.2 else None
    setup = f"histchars={choose.choice(('@+%', ',^#'))}; " if number and choose.random() < 0.08 else ""
    setup += f"setopt {' '.join(names)}" if names else ""
    before = choose.choice(UNFINISHED) if number and choose.random() < 0.3 else ""
    lines = (grammar.Grammar(choose).line() for _ in itertools.count())
    lines = itertools.islice((line for line in lines if comparable(line, setup)), options.lines)
    return fixed.Batch(f"batch {number}", tuple(lines), setup, before, styles, shows=None)


def run_batch(batch, options, tmp):
    """Compares one batch. Returns the counts, the styles seen, the differences and the hook's times."""
    # Each has its own world, so that a line that runs something is easy to find.
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="batch.", dir=tmp))
    world = tmp / "world"
    make_world(world)
    files, looks = contents(world), default_look(options.plugins)
    env = {"LC_ALL": batch.locale or options.locale, "CF_WORLD": str(world), "CF_SETUP": batch.setup}
    if batch.styles is not None:
        env["CF_STYLES"] = " ".join(batch.styles)
    is_random = batch.shows is None
    differs = lambda line, one, other: difference(line, batch.before, one, other, looks)
    counts, styles, found = collections.Counter(), set(), []

    def note(kind, line, one, other):
        """Keeps what a user could see, with a short line that shows it if there is one."""
        short = line
        if kind in ("failure", "look", "style") and len(found) < 2:
            short = shrink(sides, line, kind, differs)
            (one,), (other,) = (result[0] for result in compare(sides, [short]))
        found.append(f"{kind} in {batch.name}, setup {batch.setup!r}, after {batch.before!r}: {short!r}\n"
                     f"    original  {one}\n    blood-zsh {other}")

    sides = [Side(impl, options.plugins, tmp, env, batch.before) for impl in ("original", "blood")]
    try:
        original, blood = compare(sides, batch.lines)
        for line, one, other, error in zip(batch.lines, original[0], blood[0], blood[1]):
            kind = "failure" if error else differs(line, one, other)
            if not kind and not is_random and bool(one) != batch.shows:
                kind = "nothing to compare" if batch.shows else "unexpected regions"
            # Two empty results agree, but prove nothing. The original paints something on nearly every line.
            counts[kind or ("same" if one or not is_random or not line.strip(" \t\n\\") else "both empty")] += 1
            if not isinstance(one, str):
                styles.update(painted(one, len(line), looks)[0])
            if kind and kind != "regions":
                note(kind, line, one, error or other)
        for line, whole in zip(batch.lines[:options.typed] if is_random else (), blood[0]):
            typed = type_line(sides[1], line)
            kind = differs(line, whole, typed)
            counts[f"typed: {kind or 'same'}"] += 1
            if kind and kind != "regions":
                note(f"typed: {kind}", line, whole, typed)
        for keys in batch.keys:
            for silence in (0.06, 1):  # a busy machine can be silent before it is done
                (buffer, one), (other_buffer, other) = (press(side, keys, silence) for side in sides)
                kind = "other buffer" if buffer != other_buffer else differs(buffer, one, other)
                if all(style in live.STYLES for _, _, style in one):
                    kind = "nothing to compare"
                if not kind:
                    break
            counts[f"typed: {kind or 'same'}"] += 1
            if kind and kind != "regions":
                note(f"typed: {kind}", keys, one, other)
    finally:
        for side in sides:
            side.close()
    unseen = [name for name in live.STYLES if name not in styles]
    if batch.all_styles and unseen != fixed.UNUSED:
        found.append(f"not all styles in {batch.name}: {unseen} are missing")
    if contents(world) != files:
        counts["ran"] += 1
        found.append(f"SOMETHING RAN in {batch.name}: {sorted(set(contents(world)) - set(files))}")
    return counts, styles, found, original[2], blood[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plugins", type=pathlib.Path, required=True, help="directory of the original plugins")
    parser.add_argument("--seed", default="1")
    parser.add_argument("--first", type=int, default=0, help="number of the first random batch")
    parser.add_argument("--batches", type=int, default=60, help="how many of them; the fixed ones always run")
    parser.add_argument("--lines", type=int, default=50, help="lines in each batch")
    parser.add_argument("--typed", type=int, default=1, help="how many of them to type into blood-zsh, too, key by key")
    parser.add_argument("--locale", default="en_US.UTF-8", help="such as C, where every byte is a character")
    options = parser.parse_args()

    started = time.monotonic()
    counts, styles, found, seconds = collections.Counter(), set(), [], ([], [])
    with tempfile.TemporaryDirectory(prefix="blood-zsh-fuzz.") as tmp, \
         concurrent.futures.ProcessPoolExecutor(4) as pool:
        batches = fixed.batches(options.plugins)
        batches += [random_batch(options.first + number, options) for number in range(options.batches)]
        for job in [pool.submit(run_batch, batch, options, pathlib.Path(tmp).resolve()) for batch in batches]:
            batch_counts, batch_styles, batch_found, *times = job.result()
            counts += batch_counts
            styles |= batch_styles
            found += batch_found
            for all_of_them, more in zip(seconds, times):
                all_of_them += filter(None, more)
    for text in found[:20]:
        print(text)
    print(f"{sum(counts.values())} comparisons in {len(batches)} batches, {time.monotonic() - started:.1f} s: "
          + ", ".join(f"{count} {kind}" for kind, count in sorted(counts.items())))
    print("styles never seen:", ", ".join(name for name in live.STYLES if name not in styles) or "none")
    print("time in the hook, median:", ", ".join(
        f"{name} {statistics.median(times) * 1000:.2f} ms" for name, times in zip(("original", "blood-zsh"), seconds)))
    return 1 if found or counts["both empty"] > counts["same"] / 100 else 0


if __name__ == "__main__":
    sys.exit(main())
