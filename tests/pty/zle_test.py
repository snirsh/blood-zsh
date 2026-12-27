#!/usr/bin/env python3
"""Drives a real `zsh -f -i` through a PTY, one keystroke at a time, with blood-zsh loaded.

Every shell gets a temporary HOME and ZDOTDIR with synthetic history, so no test can reach the
user's own files. Run through scripts/test.sh, which builds the modules first. Pass test names to
run only those.
"""

import concurrent.futures.process
import fcntl
import glob
import os
import pathlib
import pty
import random
import re
import select
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[2]
ZSH = os.environ.get("ZSH_BIN", "/bin/zsh")
PATH = "/usr/bin:/bin"
TIMEOUT = 10
TEST_LIMIT = 120
ALEF = "\u05d0"  # a character of two bytes
ZLE_STARTED = b"\x1b[?2004h"  # ZLE enables bracketed paste whenever it takes over the terminal
HISTORY = "echo hi there world\necho hidden\necho hi there everyone\nls /synthetic -la\n"

SETUP = r"""
PS1='READY> '
HISTFILE=$ZDOTDIR/history HISTSIZE=100 SAVEHIST=100
fc -R
bindkey -e
zmodload zsh/parameter zsh/zleparameter zsh/mapfile

# ^X d: record the live ZLE state, as of the redraw before the next key. This key may have arrived
# together with the ones before it, and while keys wait, the glue looks nothing up.
test-dump() {
  emulate -L zsh
  # Waiting for this widget's keys, ZLE may have drawn the line without colours.
  (( $#POSTDISPLAY && ${#${(M)region_highlight:#*=blood-zsh}} || ! $+widgets[zle-line-pre-redraw] )) ||
    zle zle-line-pre-redraw -f nolast -Nw
  print -rn -- "$BUFFER" > $ZDOTDIR/buffer
  print -rn -- "$POSTDISPLAY" > $ZDOTDIR/postdisplay
  print -rn -- $CURSOR > $ZDOTDIR/cursor
  print -rn -- "${(F)region_highlight}" > $ZDOTDIR/highlights
  print -rn -- "${(kv)history}" > $ZDOTDIR/past
  print -n done > $ZDOTDIR/finished
}
# ^X b: load the buffer from a file, for bytes that are awkward to type.
test-load() { BUFFER=$mapfile[$ZDOTDIR/input] CURSOR=0 }
# ^X e: run a snippet inside a widget.
test-eval() { source $ZDOTDIR/snippet; print -n done > $ZDOTDIR/finished }
() {
  zle -N test-dump; zle -N test-load; zle -N test-eval
  local map
  for map in emacs viins vicmd; do
    bindkey -M $map '^Xd' test-dump '^Xb' test-load '^Xe' test-eval
  done
}

# Everything a load could leave behind, in a stable order.
snapshot() {
  { print -l -- ${(ok)functions} ${(ok)builtins} $module_path ${(ok)aliases}
    print -l -- precmd: $precmd_functions preexec: $preexec_functions chpwd: $chpwd_functions
    typeset +; setopt; bindkey -L; zle -lL; zstyle -L } > $ZDOTDIR/$1
}
"""


SOURCE = "source $ZDOTDIR/glue.zsh"
OTHER_PLUGIN = ("autoload -Uz add-zle-hook-widget add-zsh-hook; other-hook() {}; add-zsh-hook precmd other-hook; "
                "for hook in init pre-redraw finish; do add-zle-hook-widget line-$hook other-hook; done; unset hook")
USE_FAULTY_BLOOD = f"module_path+=({shlex.quote(str(ROOT / 'build/fault'))})"


def rest_of_newest(buffer, history=HISTORY):
    """The suggestion for `buffer`, computed independently of blood/core/suggest.blood."""
    entries = reversed(history.encode().splitlines())
    return next((entry[len(buffer):] for entry in entries if buffer and entry.startswith(buffer)), b"")


def grey(buffer, suggestion, encoding="utf-8"):
    """The region that colours `suggestion`, counted in characters."""
    start, length = (len(text.decode(encoding, "surrogateescape")) for text in (buffer, suggestion))
    return b"%d %d fg=8 memo=blood-zsh-suggestion" % (start, start + length) if suggestion else b""


def colours(buffer, directory=ROOT / "none"):
    """The regions of a simple line in `directory`: one command, then words without quotes and the like."""
    text = buffer.decode()
    assert re.fullmatch(r"[\w!/ .-]*", text), f"no model for {text!r}: say what to expect"
    found = []
    for word in re.finditer(r"[^ ]+", text):
        if not found:
            known = word[0] in ("cd", "echo", "print", "true") or shutil.which(word[0], path=PATH)
            found.append((*word.span(), "fg=green" if known else "fg=red,bold"))
        elif glob.glob(str(directory / glob.escape(word[0])) + ("*" if word.end() == len(text) else "")):
            found.append((*word.span(), "underline"))
        found += [(bang.start(), bang.start() + 1, "fg=blue") for bang in re.finditer(r"!(?=[^ ])", text)
                  if word.start() <= bang.start() < word.end()]
    return found


def regions(found, memo="blood-zsh"):
    return b"\n".join(b"%d %d %s memo=%s" % (start, end, look.encode(), memo.encode()) for start, end, look in found)


def look(*parts):
    """Regions from the parts of a line, each with its look or None. Inner regions come as nested parts."""
    found, at = [], 0
    for text, spec, *inner in parts:
        if spec:
            found.append((at, at + len(text), spec))
        for start, end, inner_spec in inner:
            found.append((at + start, at + end, inner_spec))
        at += len(text)
    return found


class Shell:
    """An interactive zsh that has sourced SETUP and, unless `load` is false, the glue.

    `before` runs ahead of the glue. The glue is reached through a symlink, and finds build/ itself.
    """

    def __init__(self, before="", load=True, locale="en_US.UTF-8", history=HISTORY):
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="blood-zsh-pty."))
        (self.home / "glue.zsh").symlink_to(ROOT / "zsh/blood-zsh.zsh")
        (self.home / "history").write_text(history)
        (self.home / "setup.zsh").write_text(SETUP)
        self.work = self.home / "work"  # an empty directory, so that no word names a file by chance
        self.work.mkdir()
        self.output = b""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(self.work)
            home = str(self.home)
            os.execve(ZSH, ["zsh", "-f", "-i"], {
                "HOME": home, "ZDOTDIR": home, "TERM": "xterm-256color",
                "LC_ALL": locale, "PATH": PATH,
            })
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
            self.wait_for_zle(0)
            self.run("source $ZDOTDIR/setup.zsh")
            if before:
                self.run(before)
            if load:
                self.run(SOURCE)
        except BaseException:
            self.__exit__()  # `with` calls it only once this method has returned
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.fd)
        if self.pid:  # still running: a hung shell ignores the hangup
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        shutil.rmtree(self.home)

    def pump(self, seconds=0.02):
        if select.select([self.fd], [], [], seconds)[0]:
            try:
                self.output += os.read(self.fd, 65536)
            except OSError:
                pass  # the shell has gone; waiting callers time out with its last output

    def wait(self, ready, what):
        deadline = time.monotonic() + TIMEOUT
        while True:
            result = ready()
            if result:
                return result
            if time.monotonic() > deadline:
                raise AssertionError(f"timed out waiting for {what}; last output {self.output[-600:]!r}")
            self.pump()

    def wait_for_zle(self, starts):
        """Waits for ZLE to start once more. Keys sent before that reach the terminal in cooked mode."""
        self.wait(lambda: self.output.count(ZLE_STARTED) > starts, "a prompt")

    def send(self, keys):
        view = memoryview(keys)
        while view:
            view = view[os.write(self.fd, view[:512]):]
            self.pump(0)

    def type(self, text, keys):
        """Types `text`, waits for its suggestion, and only then presses `keys`."""
        self.send(text)
        self.state()
        self.send(keys)

    def settle(self, keys):
        """Sends `keys` and returns the raw output, once zsh has printed some and then nothing for a while."""
        start = seen = len(self.output)
        self.send(keys)
        self.wait(lambda: len(self.output) > start, "output")
        while seen != len(self.output):
            seen = len(self.output)
            self.pump(0.2)
        return self.output[start:]

    def finished(self, keys):
        """Sends `keys` and waits until the shell reports that it ran them."""
        flag = self.home / "finished"
        flag.unlink(missing_ok=True)
        self.send(keys)
        self.wait(lambda: flag.exists() and flag.read_bytes() == b"done", keys[:80])

    def run(self, command):
        starts = self.output.count(ZLE_STARTED)
        self.finished(command.encode() + b"; print -n done > $ZDOTDIR/finished\n")
        self.wait_for_zle(starts)

    def widget(self, snippet):
        (self.home / "snippet").write_text(snippet)
        self.finished(b"\x18e")

    def load_buffer(self, buffer):
        (self.home / "input").write_bytes(buffer)
        self.send(b"\x18b")

    def file(self, name):
        return (self.home / name).read_bytes()

    def state(self):
        seen = -1
        while seen != len(self.output):  # give ZLE's own redraw a chance: ^Xd would make a burst of the last key
            seen = len(self.output)
            self.pump(0.005)
        self.finished(b"\x18d")
        return {name: self.file(name) for name in ("buffer", "postdisplay", "cursor", "highlights", "past")}

    def check_shown(self, buffer, suggestion=None, cursor=None, encoding="utf-8", found=None):
        """The live buffer is `buffer`, and the display shows `suggestion` (default: from HISTORY) after it.

        The regions are `found` (default: those of the model). If that is "any", they only have to make sense.
        """
        if suggestion is None:
            suggestion = rest_of_newest(buffer)
        state = self.state()
        equal((state["buffer"], state["postdisplay"]), (buffer, suggestion))
        suggested = grey(buffer, suggestion, encoding)
        if found == "any":
            rows = state["highlights"].split(b"\n") if state["highlights"] else []
            if suggested:
                equal(rows.pop(), suggested)
            length = len(buffer.decode(encoding, "surrogateescape"))
            for row in rows:
                start, end, _, memo = row.split(b" ")
                assert int(start) < int(end) <= length and memo == b"memo=blood-zsh", (row, length)
        else:
            rows = regions(colours(buffer, self.work) if found is None else found), suggested
            equal(state["highlights"], b"\n".join(row for row in rows if row))
        if cursor is not None:
            equal(int(state["cursor"]), cursor)

    def screen_after(self, keys, text):
        """Sends `keys`, waits for `text` ignoring colours, and returns the raw output."""
        start = len(self.output)
        self.send(keys)
        self.wait(lambda: text in plain(self.output[start:]), text)
        return self.output[start:]

    def interrupt(self):
        """Presses ^C once zsh waits for a key. It misses one that comes just before, until the next key."""
        starts = self.output.count(ZLE_STARTED)
        time.sleep(0.1)
        self.send(b"\x03")
        self.wait_for_zle(starts)

    def exit(self):
        self.send(b"\x15exit\n")
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.pid = None
                return equal(status, 0)
            self.pump()
        raise AssertionError("zsh did not exit")


def run_script(script):
    """Runs `script` in a non-interactive zsh and returns its stdout and stderr."""
    with tempfile.TemporaryDirectory(prefix="blood-zsh-pty.") as home:
        env = {"HOME": home, "ZDOTDIR": home, "PATH": PATH, "TERM": "xterm"}
        result = subprocess.run([ZSH, "-f", "-c", script], env=env, capture_output=True, timeout=TIMEOUT)
    return result.stdout, result.stderr


def plain(output):
    return re.sub(rb"\x1b\[[0-9;]*m", b"", output)


def equal(got, want):
    if got != want:
        raise AssertionError(f"got {got[:300] if isinstance(got, bytes) else got!r}, "
                             f"want {want[:300] if isinstance(want, bytes) else want!r}")


def test_suggests_while_typing():
    with Shell() as shell:
        shell.check_shown(b"")
        for buffer in (b"e", b"ec", b"echo hi", b"echo hid", b"echo hidden", b"echo hidden!"):
            shell.send(buffer[len(shell.state()["buffer"]):])
            shell.check_shown(buffer)
        shell.send(b"\x7f" * 5)
        shell.check_shown(b"echo hi", b" there everyone")  # the newest match, not the last one shown
        # The same goes for ZLE's own redraw after a single key, without the second one that test-dump makes.
        for key, shown in ((b"d", b"echo hid|den"), (b"!", b"echo hid!|"), (b"\x7f", b"echo hid|den"),
                           (b"\x7f", b"echo hi| there everyone")):
            shell.settle(key)
            shell.widget('print -rn -- "$BUFFER|$POSTDISPLAY" > $ZDOTDIR/now')
            equal(shell.file("now"), shown)
        # What the user sees: ^L redraws the line, with the suggestion in grey and `echo` in green.
        raw = shell.screen_after(b"\x0c", b"READY> echo hi there everyone")
        assert re.search(rb"\x1b\[32mecho\x1b\[(39|0)?m", raw), raw
        assert re.search(rb"hi\x1b\[(90|38;5;8)m there everyone\x1b\[(39|0)?m", raw), raw


def test_matches_a_model_over_random_edits():
    # Every step must show what searching the whole history afresh would give.
    history = "aab\nab a\naa\nabba ab\nb a\naaab\nba\nab ab a\n"
    choose = random.Random(1)
    with Shell(history=history) as shell:
        buffer = b""
        for _ in range(150):
            if choose.random() < 0.35:
                shell.send(b"\x7f")
                buffer = buffer[:-1]
            else:
                key = choose.choice((b"a", b"a", b"b", b" "))
                shell.send(key)
                buffer += key
            shell.check_shown(buffer, rest_of_newest(buffer, history))


def test_suggests_from_the_live_history():
    with Shell() as shell:
        shell.run("print -r -- first >/dev/null")
        shell.send(b"print -r -- f")
        shell.check_shown(b"print -r -- f", b"irst >/dev/null; print -n done > $ZDOTDIR/finished")
        shell.send(b"\x15")
        # A command equal to the buffer hides older, longer ones, as in zsh-autosuggestions.
        shell.widget("print -rs -- 'echo hi'")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi", b"")
        shell.send(b"\x7f")
        shell.check_shown(b"echo h", b"i")
        # With SHARE_HISTORY, that includes what other shells run, as in zsh's own $history.
        shell.send(b"\x15")
        shell.run("fc -p $ZDOTDIR/shared 100 100; setopt share_history")
        shell.run("echo hi local >/dev/null")
        with open(shell.home / "shared", "a") as shared:
            shared.write(f": {int(time.time())}:0;echo hi foreign\n")
        # After an empty line the other shell's command is the newest entry, which $history passes over.
        starts = shell.output.count(ZLE_STARTED)
        shell.send(b"\n")
        shell.wait_for_zle(starts)
        for newest in b"echo hi local", b"echo hi foreign":
            shell.send(b"echo hi")
            shell.widget("print -rn -- ${history[(r)echo hi*]} > $ZDOTDIR/newest")
            entry = shell.file("newest")
            assert entry.startswith(newest), entry
            shell.check_shown(b"echo hi", entry[7:])
            shell.send(b"\x15")
            shell.run(":")


def test_forgets_what_the_history_lacked():
    # zsh gives the number of a line that it does not keep to the next one.
    with Shell(before="setopt hist_ignore_space", history="") as shell:
        for line in (b" true secret", b"true zebra"):
            for key in line:
                shell.send(bytes([key]))
                shell.state()
            starts = shell.output.count(ZLE_STARTED)
            shell.send(b"\n")
            shell.wait_for_zle(starts)
        shell.send(b"true")
        shell.check_shown(b"true", b" zebra")


def test_remembers_what_the_history_lacks():
    # That holds only while the history and the settings stay the same, and the line starts with the same text.
    with Shell(before="calls=0; blood_suggest() { (( ++calls )); builtin blood_suggest }") as shell:
        def lookups():
            shell.widget("print -rn -- $calls > $ZDOTDIR/calls; calls=0")
            return int(shell.file("calls"))
        shell.send(b"echo x")
        shell.check_shown(b"echo x", b"")
        lookups()
        shell.send(b"yz")
        shell.check_shown(b"echo xyz", b"")
        equal(lookups(), 0)
        shell.send(b"\x7f\x7f\x7fh")
        shell.check_shown(b"echo h", b"i there everyone")
        shell.send(b"\x15")
        same_number = "repeat $HISTCMD print 'echo xyz 1' >> new; fc -p $PWD/new"  # and so the same HISTCMD
        for change, suggestion in ((same_number, b"z 1"), ("print -rs -- 'echo xyz 2'", b"z 2")):
            shell.send(b"echo x")
            shell.check_shown(b"echo x", b"")
            shell.widget(change)
            shell.send(b"y")
            shell.check_shown(b"echo xy", suggestion)
            shell.widget("[[ $HISTFILE != */new ]] || fc -P")
            shell.send(b"\x15")
        # An entry that equals the line hides longer ones, but only until the user goes on.
        shell.widget("print -rs -- 'echo hi'")
        shell.load_buffer(b"echo hi")
        shell.check_shown(b"echo hi", b"")
        shell.send(b"\x05 ")
        shell.check_shown(b"echo hi ", b"there everyone")
        shell.send(b"\x15")
        shell.run("ZSH_AUTOSUGGEST_HISTORY_IGNORE='echo x*'")
        shell.send(b"echo x")
        shell.check_shown(b"echo x", b"")
        shell.widget("ZSH_AUTOSUGGEST_HISTORY_IGNORE=")
        shell.send(b"y")
        shell.check_shown(b"echo xy", b"z 2")


def test_searches_a_long_history():
    # Far more than one page, and the only match is the oldest entry.
    history = "needle in a haystack\n" + "".join(f"hay {n:05} {'x' * (n % 90)}\n" for n in range(9000))
    with Shell(history=history, before="HISTSIZE=20000 SAVEHIST=0; fc -R") as shell:
        shell.send(b"need")
        shell.check_shown(b"need", b"le in a haystack")
        shell.send(b"\x15hay 00017")
        shell.check_shown(b"hay 00017", b" " + b"x" * 17)
        shell.send(b"\x15nothing")
        shell.check_shown(b"nothing", b"")


def test_accepts_the_suggestion():
    line = b"echo hi there everyone"
    with Shell(before="bindkey '^Xa' autosuggest-accept") as shell:
        for key in (b"\x06", b"\x05", b"\x1b[C", b"\x18a"):  # ^F, ^E, right, autosuggest-accept
            shell.type(b"echo hi", key)
            shell.check_shown(line, b"", cursor=len(line))
            shell.send(b"\x15echo hi\x02\x02")
            shell.check_shown(b"echo hi", cursor=5)  # a suggestion stays visible while the cursor moves
            shell.send(key)
            shell.check_shown(b"echo hi", cursor={b"\x05": 7, b"\x18a": 5}.get(key, 6))
            shell.send(b"\x15")
        # Accepted text is ordinary text: it runs, and it is what the history records.
        shell.type(b"echo hi", b"\x05")
        shell.screen_after(b"\n", b"\nhi there everyone\r\n")
        shell.run("fc -ln -1 > $ZDOTDIR/recent")
        equal(shell.file("recent"), line + b"\n")


def test_accepts_part_of_the_suggestion():
    with Shell() as shell:
        shell.type(b"echo h", b"")
        for buffer in (b"echo hi ", b"echo hi there ", b"echo hi there everyone"):
            shell.send(b"\x1bf")
            shell.check_shown(buffer, cursor=len(buffer))
        shell.send(b"\x15echo h\x01\x1bf")  # inside the buffer, forward-word only moves
        shell.check_shown(b"echo h", cursor=5)
        shell.send(b"\x1b2\x1bf")  # a count that crosses the end of the buffer
        shell.check_shown(b"echo hi there ", cursor=14)
        shell.type(b"\x15echo hi ", b"\x1bfw")  # typing goes on after what was accepted
        shell.check_shown(b"echo hi there w", b"orld")
        shell.send(b"\x15")
        shell.run("bindkey '^Xw' emacs-forward-word")
        shell.type(b"echo h", b"\x18w")  # this one stops at the end of the word
        shell.check_shown(b"echo hi", cursor=7)


def test_accepts_in_vi_mode():
    line = b"echo hi there everyone"
    with Shell(before="bindkey -v") as shell:
        def after(keys, buffer, cursor):
            shell.type(b"\x1b0Decho hi" if shell.state()["buffer"] else b"echo hi", b"\x1b" + keys)
            shell.check_shown(buffer, rest_of_newest(buffer), cursor)
            shell.send(b"\x1b0Di")

        after(b"", b"echo hi", 6)
        after(b"l", line, len(line) - 1)
        after(b"$", line, len(line) - 1)
        after(b"A", line, len(line))
        after(b"hl", b"echo hi", 6)
        after(b"w", b"echo hi t", 8)
        after(b"e", b"echo hi there", 12)
        after(b"2w", b"echo hi there e", 14)
        after(b"W", b"echo hi t", 8)
        after(b"E", b"echo hi there", 12)
        after(b"fv", b"echo hi there ev", 15)
        after(b"tv", b"echo hi there e", 14)
        after(b"fz", b"echo hi", 6)  # not found, so nothing is accepted
        after(b"0w", b"echo hi", 5)
        # The motion of an operator works on the typed text alone.
        after(b"0wdw", b"echo ", 4)
        after(b"dw", b"echo h", 5)
        after(b"d$", b"echo h", 5)


def test_accepts_only_when_asked():
    # A widget that calls an accepting one to move the cursor gets the typed line, not the suggestion.
    before = "run-typed() { zle end-of-line $flag; zle forward-word $flag; zle accept-line }; zle -N run-typed; bindkey '^Xr' run-typed"
    with Shell(before=before) as shell:
        for flag in "", "-w":  # -w makes ZLE name the inner widget in $WIDGET
            shell.run(f"flag={flag}; fc -p $ZDOTDIR/history 100 100")
            shell.screen_after(b"echo hi", b" there everyone")
            raw = plain(shell.screen_after(b"\x18r", b"\nhi\r\n"))
            # The suggestion was on the screen, so it has to be blanked out of the accepted line.
            assert b"there" not in raw and re.search(rb"\x1b\[K| {4}", raw.split(b"\nhi")[0]), raw
        # Another widget's text after the buffer is not a suggestion either.
        shell.send(b"echo hi")
        shell.widget("POSTDISPLAY=theirs")
        for key in (b"\x05", b"\x1bf"):
            shell.send(key)
            state = shell.state()
            equal((state["buffer"], state["postdisplay"]), (b"echo hi", b"theirs"))
        shell.send(b"!")
        state = shell.state()
        equal((state["postdisplay"], state["highlights"]), (b"theirs", regions(colours(b"echo hi!"))))
        raw = shell.screen_after(b"\n", b"hi!\r\n")  # not even when the line is done
        assert not re.search(rb"\x1b\[K| {4}", raw.split(b"\nhi!")[0]), raw
        shell.send(b"echo hi!")
        shell.widget("POSTDISPLAY=")
        shell.send(b"\x7f\x7f")
        shell.check_shown(b"echo h", b"i!")


def test_never_accepts_a_suggestion_made_for_another_buffer():
    before = ("bindkey '^Xx' autosuggest-execute; change() { BUFFER='ls -l' CURSOR=5 }; zle -N change; "
              "exec {fd}<>$ZDOTDIR/pipe; on-input() { read -u $fd; $REPLY }")
    with Shell(before="mkfifo $ZDOTDIR/pipe; " + before) as shell:
        # ZLE redraws without running its hooks after a handler, so the old suggestion is still there.
        shell.run("change-line() { zle change; print -n done > $ZDOTDIR/finished }; zle -F $fd on-input")
        for key in b"\x05", b"\x1bf":
            shell.send(b"echo hi")
            shell.check_shown(b"echo hi")
            (shell.home / "finished").unlink()
            (shell.home / "pipe").write_bytes(b"change-line\n")
            shell.wait(lambda: (shell.home / "finished").exists(), "the handler")
            shell.send(key)
            shell.check_shown(b"ls -l", b"")
            shell.send(b"\x15")
        shell.send(b"echo hi")
        shell.widget("BUFFER+=' t'; zle autosuggest-accept")
        shell.check_shown(b"echo hi t")
        # Without a suggestion for its line, autosuggest-execute runs the line.
        shell.screen_after(b"\x15echo no-such\x18x", b"\nno-such\r\n")


def test_accepts_where_zle_runs_inside_functions():
    before = "ask() { local answer; vared -p 'ASK> ' answer; print -r -- got $answer }; edit() { zle recursive-edit }"
    with Shell(before=before) as shell:
        shell.screen_after(b"ask\n", b"ASK> ")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi", found=[])  # what vared edits is no command
        shell.send(b"\x05")
        shell.screen_after(b"\n", b"\ngot echo hi there everyone\r\n")
        shell.run("zle -N edit; bindkey '^Xg' edit '^Xc' autosuggest-clear")
        shell.type(b"\x18gecho h", b"\x1bf")
        shell.check_shown(b"echo hi ", cursor=8)
        shell.send(b"\x07")  # ends recursive-edit
        shell.check_shown(b"echo hi ")
        shell.send(b"\x18c\x18g")  # which goes on with what is on display, not with its last suggestion
        shell.check_shown(b"echo hi ", b"")
        shell.send(b"t")
        shell.check_shown(b"echo hi t")
        shell.send(b"\x05")
        shell.check_shown(b"echo hi there everyone", b"")
        # A widget may accept what recursive-edit left on display, but moving the cursor is no such request.
        shell.send(b"\x07\x15")
        shell.run("edit() { zle recursive-edit; zle $then }; leave() { zle .accept-line }; zle -N leave; "
                  "bindkey '^Xq' leave")
        for then, want in ("autosuggest-accept", b"echo hi there everyone"), ("end-of-line -w", b"echo hi"):
            for key in b"\x18q", b"\x07":
                shell.run(f"then=({then})")
                shell.send(b"\x18gecho hi")
                shell.check_shown(b"echo hi")
                shell.send(key)
                shell.check_shown(want)
                shell.send(b"\x15")
        shell.send(b"\x18gecho hi")
        shell.widget("zle end-of-line -w")
        shell.check_shown(b"echo hi")
        shell.send(b"\x07\x15")
        # A burst inside recursive-edit ends with a lookup, not with what the outer level shows: here, nothing.
        shell.type(b"echo hi", b"\x18c")
        shell.check_shown(b"echo hi", b"")
        shell.type(b"\x18g", b"x\x7f")
        shell.check_shown(b"echo hi")
        shell.send(b"\x07\x15")
        # However much an inner level showed, the outer one's suggestion comes back, and is still the glue's.
        shell.run("ZSH_AUTOSUGGEST_ACCEPT_WIDGETS+=(minibuffer); autoload -Uz read-from-minibuffer; "
                  "minibuffer() { read-from-minibuffer 'ASK> ' }; zle -N minibuffer; bindkey '^Xm' minibuffer")
        shell.type(b"echo hi", b"\x02\x18m")
        for inner in b"ls", b"\x15echo h", b"\x15echo hid":
            shell.send(inner)
            equal(shell.state()["postdisplay"], rest_of_newest(inner.lstrip(b"\x15")))
        shell.send(b"\n")
        shell.check_shown(b"echo hi", cursor=6)
        shell.send(b"\x05z")
        shell.check_shown(b"echo hiz", b"")


def test_works_with_a_transient_prompt():
    # This common setup edits every line inside recursive-edit, within the zle-line-init hook.
    before = ("zle-line-init() { [[ $CONTEXT == start ]] || return 0; zle .recursive-edit; local -i ret=$?; "
              "PS1='> ' zle .reset-prompt; if (( ret )); then zle .send-break; else zle .accept-line; fi }; "
              "run-typed() { zle end-of-line -w; zle accept-line }; zle -N run-typed; bindkey '^Xr' run-typed")
    with Shell(before=before) as shell:
        def prompt_after(keys, text):
            """ZLE_STARTED comes only when the hook ends, so this waits for the next prompt itself."""
            start = len(shell.output)
            shell.send(keys)
            prompt = re.escape(text) + rb"[^>]*READY> \x1b\[K"
            shell.wait(lambda: re.search(prompt, plain(shell.output[start:])), prompt)
        prompt_after(b"zle -N zle-line-init\n", b"%")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        prompt_after(b"\x18r", b"\nhi\r\n")
        shell.send(b"echo hid")
        shell.check_shown(b"echo hid")
        prompt_after(b"\x05\n", b"\nhidden\r\n")
        shell.type(b"echo hid", b"\x1bf")
        shell.check_shown(b"echo hidden", b"")
        shell.send(b"\x15echo hi")
        shell.widget("blood-zsh-unload")
        prompt_after(b"\n", b"\nhi\r\n")
        assert b"not found" not in shell.output, shell.output


def test_accepts_only_what_could_be_seen():
    # Nobody can have seen a suggestion while more keys wait, so an accept key among them must not take one.
    before = ("bindkey -s '^Xm' 'echo h^E' '^Xr' 'echo h^E^M'; bindkey '^Xg' recursive-edit; "
              "feed() { zle -U $'echo h\\C-e' }; zle -N feed; bindkey '^Xf' feed")
    with Shell(before=before) as shell:
        for keys in b"echo h\x05", b"\x18m", b"\x18f", b"echo h\x1bf", b"\x18gecho h\x05":
            shell.send(keys)
            shell.check_shown(b"echo h", cursor=6)  # and the suggestion appears after the last key
            shell.send(b"\x05")
            shell.check_shown(b"echo hi there everyone", b"")
            shell.send(b"\x15")
        shell.send(b"\x07")  # ends recursive-edit
        # Nor does the old suggestion stay beside the new text, should zsh draw after all.
        (shell.home / "snippet").write_text('print -rn -- "$BUFFER|$POSTDISPLAY" > $ZDOTDIR/now; print -n done > $ZDOTDIR/finished')
        shell.type(b"echo hi", b"")
        shell.finished(b"z\x18e")
        equal(shell.file("now"), b"echo hiz|")
        shell.send(b"\x15")
        shell.screen_after(b"\x18r", b"\nh\r\n")
        shell.screen_after(b"echo h\x05\n", b"\nh\r\n")
    # The key that ends a search waits until the search has ended, and the search hid the suggestion.
    before = "bindkey '^Xs' history-incremental-search-forward '^Xt' beginning-of-history '^Xx' autosuggest-execute"
    with Shell(history="first\necho hi\necho hi there everyone\n", before=before) as shell:
        shell.type(b"\x18t", b"")
        shell.settle(b"\x18secho hi")
        shell.send(b"\x05")
        shell.check_shown(b"echo hi")
        shell.send(b"\x15")
        shell.run(":")
        shell.type(b"echo", b"")
        shell.settle(b"\x12echo hi")
        shell.settle(b"\x12")  # the older entry, `echo hi`, which lies along the hidden suggestion
        shell.settle(b"\x18s")  # turns round, which leaves the cursor at the end of the match
        shell.send(b"\x05\x05")
        shell.check_shown(b"echo hi", cursor=7)
        shell.send(b"\x15")
        shell.run(":")
        shell.type(b"echo", b"")
        shell.settle(b"\x12echo hi")
        shell.settle(b"\x12")
        shell.screen_after(b"\x18x", b"hi\r\n")  # and not `hi there everyone`


def test_moving_through_history_hides_the_suggestion():
    history = "echo hi there everyone\necho hi newer\necho hi\n"
    with Shell(before="bindkey '^P' up-line-or-history", history=history) as shell:
        shell.run("fc -p $ZDOTDIR/history 100 100")  # so that the newest entry is not a command of this test
        shell.send(b"\x10")
        shell.check_shown(b"echo hi", b"")
        shell.send(b"\x02")  # only an edit brings suggestions back
        shell.check_shown(b"echo hi", b"")
        shell.send(b"\x05 ")
        shell.check_shown(b"echo hi ", b"newer")
        # A line that starts out filled was not typed either, even after ^C.
        shell.send(b"\x15")
        shell.run("print -z 'echo hi t'")
        shell.check_shown(b"echo hi t", b"")
        shell.send(b"h")
        shell.check_shown(b"echo hi th", b"ere everyone")
        shell.send(b"\x1bqls")  # push-line
        shell.check_shown(b"ls", b"")
        shell.interrupt()
        shell.check_shown(b"echo hi th", b"")


def test_every_history_widget_hides_the_suggestion():
    names = """history-search-forward history-search-backward history-beginning-search-forward
        history-beginning-search-backward history-beginning-search-forward-end history-beginning-search-backward-end
        history-substring-search-up history-substring-search-down up-line-or-beginning-search
        down-line-or-beginning-search up-line-or-history down-line-or-history accept-line copy-earlier-word""".split()
    # The user's own redraw hook runs first, and must not pass for the last widget.
    with Shell(before="recall() { BUFFER='echo hi' }; own() { : }; zle -N zle-line-pre-redraw own") as shell:
        for name in names + ["no-history-widget"]:
            shell.run(f"zle -N {name} recall; bindkey '^Xh' {name}; zle -A .accept-line accept-line")
            shell.widget(f"zle -N {name} recall")
            shell.send(b"\x18h")
            shell.check_shown(b"echo hi", None if name == "no-history-widget" else b"")
            shell.widget("zle -A .accept-line accept-line")
            shell.send(b"\x15")


def test_incremental_search_hides_the_suggestion():
    with Shell(before="autoload -Uz add-zle-hook-widget; searching() { seen+=(\"$BUFFER|$POSTDISPLAY\") }; "
                      "add-zle-hook-widget isearch-update searching") as shell:
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        shell.send(b"\x12echo hi there\x07")  # cancelling the search restores the line and its suggestion
        shell.check_shown(b"echo hi")
        # Each entry shows the redraw before it. ZLE counts a search as active from its first character on.
        shell.widget("print -rn -- ${(F)seen[3,-1]} > $ZDOTDIR/seen")
        seen = shell.file("seen").split(b"\n")
        assert len(seen) == 12 and all(line.endswith(b"|") for line in seen), seen
        shell.send(b"\x12dden\x1b[D")
        shell.check_shown(b"echo hidden", b"")


def test_completion_updates_the_suggestion():
    before = "autoload -Uz compinit; compinit -u -d $ZDOTDIR/dump; zstyle ':completion:*' menu select; : > hidden-file"
    with Shell(before=before, history="cat hidden-file | sort\ncat hid\n") as shell:
        shell.send(b"cat hid")
        shell.check_shown(b"cat hid", b"")
        shell.send(b"\t")
        # The space is a suffix, which the next key may take back.
        shell.check_shown(b"cat hidden-file ", b"| sort",
                          found=[(0, 3, "fg=green"), (4, 15, "underline"), (15, 16, "bold")])


def test_completion_menus_hide_the_suggestion():
    # zsh would draw it in the colour of typed text there, as if the menu had inserted it.
    before = ("autoload -Uz compinit; compinit -u -d $ZDOTDIR/dump; zmodload zsh/complist; "
              "zstyle ':completion:*' menu select; mkdir -p Documents Downloads; bindkey '^@' autosuggest-accept; "
              "setopt ignore_eof")
    with Shell(before=before, history="cd Downloads/old && ls\ncd Documents/new && ls\n") as shell:
        for _ in range(2):
            shell.send(b"cd D")
            shell.check_shown(b"cd D", b"ocuments/new && ls")
            shell.settle(b"\t")  # completes what the two have in common, without a menu yet
            shell.check_shown(b"cd Do", b"cuments/new && ls")
            menu = b"".join(shell.settle(b"\t") for _ in range(3))  # lists, then picks one after the other
            assert b"&&" not in re.sub(rb"\x1b\[90m.*?\x1b\[39m", b"", menu), menu
            shell.send(b"\n")
            shell.check_shown(b"cd Downloads/", b"old && ls",
                              found=[(0, 2, "fg=green"), (3, 13, "underline"), (12, 13, "bold")])
            shell.send(b"\x05")
            shell.check_shown(b"cd Downloads/old && ls", b"", found=[(0, 2, "fg=green"), (20, 22, "fg=green")])
            shell.send(b"\x15")
            shell.run("autoload -Uz compinit; compinit -u -d $ZDOTDIR/dump")  # makes the widgets afresh
        # The key that ends the menu does not get what the menu hid.
        shell.type(b"cd Do", b"")
        shell.settle(b"\t")
        assert b"cd Documents/" in plain(shell.settle(b"\t"))
        shell.send(b"\0")
        shell.check_shown(b"cd Documents/", b"new && ls",
                          found=[(0, 2, "fg=green"), (3, 13, "underline"), (12, 13, "bold")])
        shell.send(b"\x15")
        # What zsh and compinit treat specially is still a completion widget: compdump saves those, and in
        # a menu, ^Xn goes on to the next tag.
        shell.run("compdump")
        assert b"\nzle -C _complete_help .complete-word _complete_help\n" in shell.file("dump")
        shell.run("tags() {}; compdef '_alternative \"a:a:(Dx Dy)\" \"b:b:(Dp Dq)\"' tags; "
                  "zstyle ':completion:*:*:tags:*' tag-order a b")
        shell.settle(b"tags D\t")
        shell.settle(b"\t")
        shell.settle(b"\x18n")
        shell.settle(b"\t")
        shell.send(b"\n")
        equal(shell.state()["buffer"].rstrip(), b"tags Dp")
        shell.send(b"\x15")
        shell.screen_after(b"\x04", b"use 'exit' to exit")
        # A trap can unload everything while the menu is open. The key that ends the menu then finds it gone.
        shell.run("TRAPUSR1() { blood-zsh-unload; : > $ZDOTDIR/unloaded }")
        shell.type(b"cd Do", b"")
        shell.settle(b"\t")
        shell.settle(b"\t")
        os.kill(shell.pid, signal.SIGUSR1)
        shell.wait((shell.home / "unloaded").exists, "the trap")
        shell.send(b"\n")
        state = shell.state()
        equal((state["buffer"], state["postdisplay"], state["highlights"]), (b"cd Documents/", b"", b""))
        assert b"not found" not in shell.output, shell.output
        shell.send(b"\x15")
        shell.run("print -rn -- ${(M)${(k)functions}:#*blood*} $widgets[expand-or-complete] > $ZDOTDIR/left")
        equal(shell.file("left"), b"completion:.expand-or-complete:_main_complete")


def test_leaves_no_suggestion_on_an_abandoned_line():
    transient = ("zle-line-init() { zle .recursive-edit; local -i ret=$?; if (( ret )); then zle .send-break; "
                 "else zle .accept-line; fi }; init() { zle -N zle-line-init }; zle -N init; bindkey '^Xi' init")
    block = b"if :; then\n", b"then> "
    for start, prompt, key in ((b"", b"", b"\x07"), (*block, b"\x07"), (*block, b"\x18p"), (*block, b"\x18q"),
                               (b"\x18i:\n", b"READY> ", b"\x07")):
        with Shell(before=f"bindkey '^Xp' push-input '^Xq' push-line-or-edit; {transient}") as shell:
            shell.screen_after(start, prompt)
            shell.screen_after(b"echo hi", b" there everyone")
            drawn = shell.screen_after(key, b"\n").split(b"\n")[0]
            assert re.search(rb"\x1b\[[JK]| {15}", plain(drawn)) and b"there" not in plain(drawn), (start, key, drawn)


def test_control_widgets():
    widgets = {"clear": b"c", "fetch": b"f", "enable": b"n", "disable": b"o", "toggle": b"t", "execute": b"x"}
    before = "; ".join(f"bindkey '^X{key.decode()}' autosuggest-{name}" for name, key in widgets.items())
    with Shell(before=before) as shell:
        def press(name):
            shell.send(b"\x18" + widgets[name])
        shell.send(b"echo hi")
        press("clear")
        shell.check_shown(b"echo hi", b"")
        press("fetch")
        shell.check_shown(b"echo hi")
        for off, on in (("disable", "enable"), ("toggle", "toggle")):
            press(off)
            shell.check_shown(b"echo hi", b"")
            shell.send(b" ")
            shell.check_shown(b"echo hi ", b"")
            press("fetch")  # an explicit request still works, and typing along keeps the result
            shell.send(b"t")
            shell.check_shown(b"echo hi t")
            shell.send(b"\x7f\x7f")
            shell.check_shown(b"echo hi", b"")
            press(on)
            shell.check_shown(b"echo hi")
        shell.screen_after(b"\x18x", b"\nhi there everyone\r\n")


def test_settings():
    with Shell(before="ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE=fg=99,bold ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE=7") as shell:
        shell.send(b"echo hi")
        equal(shell.state()["highlights"].split(b"\n")[-1], b"7 22 fg=99,bold memo=blood-zsh-suggestion")
        shell.send(b" the")  # past the limit, but along the suggestion
        equal(shell.state()["postdisplay"], b"re everyone")
        shell.send(b"\x7f")
        equal(shell.state()["postdisplay"], b"")
        shell.type(b"\x15echo hi", b"\x1bf")
        equal(shell.state()["postdisplay"], b"there everyone")
        shell.send(b"\x1bf")
        equal(shell.state()["postdisplay"], b"everyone")
        shell.send(b"\x15")
        shell.run("unset ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE; ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE=fg=8")
        # Ignored entries are passed over; the pattern has extended globbing and must match entirely.
        for pattern, want in (("*everyone", b"dden"), ("(#i)ECHO*(world|one)", b"dden"), ("echo hi*", b""),
                              ("everyone", b" there everyone"), ("echo hi*~*world", b" there world"),
                              ("ls*|*one", b"dden"), ("$(touch pwned)", b" there everyone")):
            shell.run(f"ZSH_AUTOSUGGEST_HISTORY_IGNORE={shlex.quote(pattern)}")
            shell.send(b"echo hi")
            shell.check_shown(b"echo hi", want)
            shell.send(b"\x15")
        equal(list(shell.work.iterdir()), [])
        # The widget lists can change at any time, and may name widgets that do not exist.
        shell.run("unset ZSH_AUTOSUGGEST_HISTORY_IGNORE; ZSH_AUTOSUGGEST_ACCEPT_WIDGETS=(backward-char no-such); "
                  "ZSH_AUTOSUGGEST_EXECUTE_WIDGETS=(end-of-line); ZSH_AUTOSUGGEST_CLEAR_WIDGETS+=(self-insert)")
        shell.type(b"echo hi", b"\x06")
        shell.check_shown(b"echo hi", b"")
        shell.send(b"\x15")
        # Clearing wins over accepting. Enter never accepts by default, as accept-line is in the clear list.
        shell.run("ZSH_AUTOSUGGEST_CLEAR_WIDGETS=(end-of-line accept-line); ZSH_AUTOSUGGEST_EXECUTE_WIDGETS+=(accept-line)")
        shell.type(b"echo hi", b"\x05")
        shell.check_shown(b"echo hi", b"")
        shell.type(b"\x15echo hid", b"")
        shell.screen_after(b"\n", b"\nhid\r\n")
        shell.run("ZSH_AUTOSUGGEST_CLEAR_WIDGETS=(end-of-line)")
        shell.type(b"echo hi th", b"")
        shell.screen_after(b"\n", b"\nhi there everyone\r\n")
        assert b"nested" not in shell.output, shell.output
        shell.run("ZSH_AUTOSUGGEST_CLEAR_WIDGETS=() ZSH_AUTOSUGGEST_EXECUTE_WIDGETS=(end-of-line)")
        shell.type(b"echo hi", b"\x06\x02")
        shell.check_shown(b"echo hi there everyone", b"", cursor=22)
        shell.type(b"\x15echo hi", b"")
        shell.screen_after(b"\x05", b"\nhi there everyone\r\n")
        shell.screen_after(b"echo no-such\x05", b"\nno-such\r\n")  # and without a suggestion


def test_ignore_patterns_that_zsh_struggles_with():
    # zsh's matcher overflows the stack on long entries, so one of over 1024 characters counts as ignored.
    history = f"echo hi there\necho {ALEF * 1000}\necho {'y' * 1100}\necho {'z' * 50000}\n"
    with Shell(history=history) as shell:
        for pattern, want in ("?(#c50,)", b" hi there"), ("(((((a|b)|c)|e)|[[:alnum:]])| )#e", " {}".format(ALEF * 1000).encode()):
            shell.run(f"ZSH_AUTOSUGGEST_HISTORY_IGNORE={shlex.quote(pattern)}; fc -p $ZDOTDIR/history 100 100")
            shell.send(b"echo")
            shell.check_shown(b"echo", want)
            shell.send(b"\x15")
        shell.exit()
    # This pattern takes zsh many seconds, and ^C has to stop it.
    history = "git add " + " ".join(f"src/a/b{n}.c" for n in range(80)) + "\n"
    with Shell(history=history, before="ZSH_AUTOSUGGEST_HISTORY_IGNORE='*/*/*/*/*/*:*'") as shell:
        starts = shell.output.count(ZLE_STARTED)
        shell.send(b"g")
        shell.pump(0.3)
        started = time.monotonic()
        shell.send(b"\x03")
        shell.wait_for_zle(starts)
        assert time.monotonic() - started < 2
        # So does a trap that fails, and an entry that may be an ignored one is not shown then.
        shell.run("TRAPUSR1() { print -n done > $ZDOTDIR/finished; return 1 }")
        (shell.home / "finished").unlink()
        shell.send(b"g")
        shell.pump(0.3)
        os.kill(shell.pid, signal.SIGUSR1)
        shell.wait((shell.home / "finished").exists, "the trap")
        time.sleep(0.1)
        shell.widget('print -rn -- "$BUFFER|$POSTDISPLAY" > $ZDOTDIR/now')  # state() would look it up again
        equal(shell.file("now"), b"g|")
        shell.interrupt()
        # Unloading from a trap in the middle of the match waits for the hook to end.
        shell.run("TRAPUSR1() { blood-zsh-unload; print -n done > $ZDOTDIR/finished; return $failing }")
        for failing in b"0", b"1":
            shell.run(f"failing={failing.decode()}; ZSH_AUTOSUGGEST_HISTORY_IGNORE='*/*/*/*:*'; {SOURCE}")
            (shell.home / "finished").unlink()
            shell.send(b"g")
            shell.pump(0.2)
            os.kill(shell.pid, signal.SIGUSR1)
            shell.wait((shell.home / "finished").exists, "the trap")
            time.sleep(0.1)
            shell.send(b"!")
            state = shell.state()
            equal((state["buffer"], state["postdisplay"], state["highlights"]), (b"g!", b"", b""))
            shell.send(b"\x15")
            shell.run("print -rn -- ${(M)${(k)functions}:#*blood*} > $ZDOTDIR/left")
            equal(shell.file("left"), b"")
        assert b"not found" not in shell.output, shell.output
        shell.run(SOURCE)
        shell.run("unset ZSH_AUTOSUGGEST_HISTORY_IGNORE")
        shell.send(b"git ad")
        shell.check_shown(b"git ad", history.encode()[6:-1])
        shell.exit()


def test_ignore_patterns_stay_fast_on_a_long_history():
    # A quarter of the entries match the buffer and are ignored. Quadratic time would take 50 times longer.
    history = "".join(f"{'cd' if n % 4 == 0 else 'ls'} /src/{n}\n" for n in range(50000))
    with Shell(history=history, before="HISTSIZE=60000 SAVEHIST=0; fc -R; ZSH_AUTOSUGGEST_HISTORY_IGNORE='cd *'") as shell:
        shell.send(b"cd")
        shell.check_shown(b"cd", b"")
        shell.widget("typeset -F SECONDS=0; repeat 10 blood_suggest; print -rn -- $SECONDS > $ZDOTDIR/seconds")
        seconds = float(shell.file("seconds"))
        assert seconds < 0.8, seconds


def test_shares_widgets_with_other_plugins():
    wrap = ("zle -A forward-char other-{0}; wrapper-{0}() {{ (( ++calls )); zle other-{0} }}; "
            "zle -N forward-char wrapper-{0}")
    with Shell(before=f"calls=0; {wrap.format(1)}") as shell:
        def check(calls, accepted=True):
            shell.run("calls=0")
            shell.type(b"echo hi", b"\x06")
            if accepted:
                shell.check_shown(b"echo hi there everyone", b"", cursor=22)
            else:
                equal(shell.state()["buffer"], b"echo hi")
            shell.widget("print -rn -- $calls > $ZDOTDIR/calls")
            equal(shell.file("calls"), b"%d" % calls)
            shell.send(b"\x15")
        check(1)
        shell.run(wrap.format(2))  # wraps this module's wrapper, which then wraps the result
        check(2)
        shell.run("snapshot twice")
        shell.run(":")
        shell.run("snapshot thrice")
        equal(shell.file("thrice"), shell.file("twice"))
        # The wrapper caught in the middle stays usable without the module, and does not pile up.
        shell.run("blood-zsh-unload")
        check(2, accepted=False)
        shell.run("snapshot unloaded")
        for _ in range(2):
            shell.run(SOURCE)
            check(2)
            shell.run("blood-zsh-unload")
        shell.run("snapshot unloaded-again")
        equal(shell.file("unloaded-again"), shell.file("unloaded"))


def test_unloading_keeps_copies_of_widgets_working():
    with Shell() as shell:
        shell.run("zle -A end-of-line copy; bindkey '^Xm' copy; zle -A forward-char saved")
        shell.run("zle -A backward-char forward-char; blood-zsh-unload")
        shell.type(b"echo hi", b"\x06")
        equal(shell.state()["cursor"], b"6")  # the widget that replaced the wrapper is still there
        shell.send(b"\x15")
        shell.run("zle -A saved forward-char")
        for key in b"\x18m", b"\x06\x06":
            shell.send(b"\x15echo hi\x02\x02" + key)
            state = shell.state()
            equal((state["buffer"], state["cursor"]), (b"echo hi", b"7"))
        assert b"No such" not in shell.output, shell.output


def test_copies_keep_their_own_builtin():
    with Shell() as shell:
        shell.run("zle -A forward-char copy; bindkey '^Xm' copy; zle -A .beginning-of-line forward-char")
        for key, cursor in (b"\x18m", b"6"), (b"\x06", b"0"):
            shell.send(b"echo hi\x02\x02" + key)
            equal(shell.state()["cursor"], cursor)
            shell.send(b"\x05\x15")


def test_accepts_through_other_plugins_wrappers():
    # A plugin may call the wrapped widget's function directly, or list a copy of the widget.
    by_name = "previous=${widgets[forward-char]#user:}; mine() { $previous \"$@\" }; zle -N forward-char mine"
    copy = "zle -A end-of-line copy; bindkey '^Xm' copy; ZSH_AUTOSUGGEST_ACCEPT_WIDGETS+=(copy)"
    with Shell() as shell:
        shell.run(f"{by_name}; {copy}")
        for _ in range(3):
            for key in b"\x06", b"\x18m":
                shell.type(b"echo hi", key)
                shell.check_shown(b"echo hi there everyone", b"")
                shell.send(b"\x15")
            shell.run(f"{SOURCE}; {copy}")
        shell.run("blood-zsh-unload")
        for key, cursor in (b"\x06", b"6"), (b"\x18m", b"7"):
            shell.send(b"echo hi\x02\x02" + key)
            state = shell.state()
            equal((state["buffer"], state["cursor"]), (b"echo hi", cursor))
            shell.send(b"\x15")
        assert b"not found" not in shell.output, shell.output


def test_originals_get_their_options_arguments_and_status():
    before = ("setopt ksh_arrays; mine() { print -rn -- \"${options[ksharrays]} $*\" > $ZDOTDIR/called; return 3 }; "
              "zle -N forward-char mine")
    with Shell(before=before) as shell:
        shell.widget("zle forward-char -- a b; print -rn -- \" $?\" >> $ZDOTDIR/called")
        equal(shell.file("called"), b"on a b 3")


def test_survives_replaced_hooks():
    replace = "{0}() {{ log+={0} }}; for hook in init pre-redraw finish; do zle -N zle-line-$hook {0}; done"
    with Shell() as shell:
        def called(step):
            shell.run(step)
            shell.run("log=")
            shell.send(b"echo hi")
            shell.check_shown(b"echo hi")
            shell.widget("print -rn -- $log > $ZDOTDIR/log")
            shell.send(b"\x15")
            for key in b"\x10", b"\x10", b"\x0e":  # hooks do not hide that the last widget moved through the history
                shell.send(key)
                equal(shell.state()["postdisplay"], b"")
            shell.send(b"\x15")
            return set(shell.file("log").decode())
        # As without this module, a hook runs until something takes its place.
        equal(called(replace.format("a")), {"a"})
        equal(called(replace.format("b")), {"b"})
        equal(called("for hook in init pre-redraw finish; do zle -D zle-line-$hook; done"), set())


def test_survives_wrapped_hooks():
    each = "for hook in init pre-redraw finish; do {} done; unset hook"
    by_copy = each.format("zle -A zle-line-$hook saved-$hook; "
                          "eval \"wrap-$hook() { (( ++wrapped )); zle saved-$hook -- \\\"\\$@\\\" }\"; "
                          "zle -N zle-line-$hook wrap-$hook;")
    by_name = each.format("eval \"name-$hook() { (( ++wrapped )); ${widgets[zle-line-$hook]#user:} \\\"\\$@\\\" }\"; "
                          "zle -N zle-line-$hook name-$hook;")
    copied_and_replaced = each.format("zle -A zle-line-$hook copy-$hook; zle -N zle-line-$hook count;")
    wrapped = "[[ ${widgets[zle-line-$hook]-} == user:wrap-$hook ]]"
    before_every_prompt = (f"again() {{ {by_copy.replace('do ', f'do {wrapped} && continue; ', 1)} }}; "
                           "autoload -Uz add-zsh-hook; add-zsh-hook precmd again")
    failing = each.format("zle -N zle-line-$hook fail;")
    late_plugin = f"{OTHER_PLUGIN}; add-zle-hook-widget line-pre-redraw count"
    cases = [(f"{OTHER_PLUGIN}; {wrap}", ":") for wrap in (by_copy, by_name, copied_and_replaced)]
    cases += [(OTHER_PLUGIN, wrap) for wrap in (by_copy, by_name, copied_and_replaced, late_plugin)]
    cases += [(":", wrap) for wrap in (by_copy, by_name, copied_and_replaced, late_plugin, failing)]
    cases += [(failing, ":"), (":", f"{by_copy}; {by_name}; {copied_and_replaced}"), (":", before_every_prompt)]
    setup = "wrapped=0; count() { (( ++wrapped )); return 0 }; fail() { (( ++wrapped )); return 1 }; "
    for before, after in cases:
        with Shell(before=setup + before) as shell:
            shell.run(after)
            for step in ":", SOURCE, f"blood-zsh-unload; {SOURCE}":
                shell.run(step)
                shell.run("wrapped=0")
                shell.send(b"echo hi")
                shell.check_shown(b"echo hi")
                shell.widget("print -rn -- $wrapped > $ZDOTDIR/wrapped; updates=0; "
                             "functions[real-update]=$functions[_blood-zsh-update]; "
                             "_blood-zsh-update() { (( ++updates )); real-update }; zle zle-line-pre-redraw -Nw; "
                             "functions[_blood-zsh-update]=$functions[real-update]; "
                             "print -rn -- $updates > $ZDOTDIR/updates")
                calls = int(shell.file("wrapped"))
                assert 5 < calls < 60, (before, after, step, calls)  # the other plugin's part still runs
                equal(shell.file("updates"), b"1")  # and the glue's only once, however many wrappers there are
                shell.send(b"\x15")
            shell.send(b"echo hi")
            shell.widget("blood-zsh-unload")
            shell.send(b"!")
            state = shell.state()
            equal((state["buffer"], state["postdisplay"], state["highlights"]), (b"echo hi!", b"", b""))
            assert not re.search(rb"recursion|FUNCNEST|No such|not found", shell.output), shell.output
            shell.exit()


def test_works_with_plugins_that_wrap_every_widget():
    # Some highlighters do this, and may load long after the glue. They know `builtin` widgets only by
    # name, and skip the names that start with a dot.
    wrap_all = ("for w in ${(k)widgets:#(.*|orig-*|test-*|run-help)}; do case $widgets[$w] in (user:*) zle -N orig-$w ${widgets[$w]#*:}; "
                "eval \"_all_$w() { zle orig-$w -- \\\"\\$@\\\" }\" ;; (builtin) eval \"_all_$w() { zle .$w -- \\\"\\$@\\\" }\" ;; "
                "(*) continue ;; esac; zle -N $w _all_$w; done; unset w")
    for before, after in (wrap_all, ":"), (":", wrap_all):
        with Shell(before=before) as shell:
            shell.run(after)
            for _ in range(2):
                for keys, cursor in (b"\x01\x06\x06", b"2"), (b"\x01\x1b[C", b"1"), (b"\x01\x05", b"7"), (b"\x01\x1bf", b"5"):
                    shell.send(b"echo zz" + keys)
                    state = shell.state()
                    equal((state["buffer"], state["cursor"]), (b"echo zz", cursor))
                    shell.send(b"\x15\x0b")
                shell.type(b"echo hi", b"\x06")
                shell.check_shown(b"echo hi there everyone", b"")
                shell.send(b"\x15")
                shell.run(f"blood-zsh-unload; {SOURCE}")
            assert b"No such" not in shell.output, shell.output


def test_restored_wrappers_work_after_reloading():
    # The plugin that replaced these widgets puts the glue's wrappers back while the glue is unloaded.
    names = "forward-char zle-line-pre-redraw"
    with Shell() as shell:
        shell.run(f"other() {{ return 0 }}; for w in {names}; do zle -A $w saved-$w; zle -N $w other; done")
        shell.run(f"blood-zsh-unload; for w in {names}; do zle -A saved-$w $w; done; unset w")
        shell.type(b"echo hi", b"\x06")
        equal(shell.state()["postdisplay"], b"")
        shell.send(b"\x15")
        shell.run(SOURCE)
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        shell.send(b"\x06")
        shell.check_shown(b"echo hi there everyone", b"")


def test_unloads_from_a_wrapped_hook():
    # The hook that is running unloads the glue, or reloads it, below another plugin's wrapper.
    hook = "mine() { if [[ $BUFFER == *! && -z $done ]]; then done=1; blood-zsh-unload; %s; fi }; zle -N zle-line-pre-redraw mine"
    wrap = "outer() { zle inner -- \"$@\" }; zle -A zle-line-pre-redraw inner; zle -N zle-line-pre-redraw outer"
    for then, suggestion in (":", b""), (SOURCE, b" there"):
        with Shell(history="echo hi! there\n", before=hook % then) as shell:
            shell.run(wrap)
            shell.run(":")
            shell.send(b"echo hi")
            shell.check_shown(b"echo hi", b"! there")
            shell.send(b"!")
            state = shell.state()
            equal((state["buffer"], state["postdisplay"]), (b"echo hi!", suggestion))
            assert b"not found" not in shell.output, shell.output


def test_wrappers_do_not_pile_up():
    # A plugin may set the hooks and widgets afresh before every prompt.
    before = ("autoload -Uz add-zsh-hook; mine() { return 0 }; move() { zle .forward-char }; add-zsh-hook precmd again; "
              "again() { zle -N zle-line-init mine; zle -N zle-line-pre-redraw mine; zle -N forward-char move }")
    with Shell(before=before) as shell:
        shell.run(":")
        shell.run("snapshot early")
        for _ in range(5):
            shell.run(":")
        shell.run("snapshot late")
        equal(shell.file("late"), shell.file("early"))
        shell.type(b"echo hi", b"\x06")
        shell.check_shown(b"echo hi there everyone", b"")


def test_survives_keys_bound_to_deleted_widgets():
    # zsh 5.9 itself crashes on ${(v)widgets} after this.
    with Shell(before="gone() {}; zle -N gone; bindkey '^Xq' gone; zle -D gone") as shell:
        shell.run(":")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        shell.widget("blood-zsh-unload")
        shell.send(b"\x15")
        shell.run(SOURCE)
        shell.run("blood-zsh-unload")
        shell.exit()


def test_survives_widgets_that_read_input():
    before = "autoload -Uz read-from-minibuffer; ask() { local REPLY; read-from-minibuffer 'Name? ' }; zle -N ask; bindkey '^Xs' ask"
    with Shell(before=before) as shell:
        for keys in b"bob\n", b"echo h\n", b"\x07", b"echo h\x05\n":
            shell.send(b"echo hi\x18s")
            shell.wait(lambda: b"Name?" in shell.output, "the question")
            shell.send(keys)
            shell.check_shown(b"echo hi")
            shell.send(b" t")
            shell.check_shown(b"echo hi t")
            shell.send(b"\x05")
            shell.check_shown(b"echo hi there everyone", b"")
            shell.send(b"\x15")


def test_unloads_from_a_handler():
    with Shell(before="mkfifo $ZDOTDIR/pipe; exec {fd}<>$ZDOTDIR/pipe") as shell:
        shell.run("on-input() { read -u $fd; blood-zsh-unload; print -n done > $ZDOTDIR/finished }; zle -F $fd on-input")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        (shell.home / "finished").unlink()
        (shell.home / "pipe").write_bytes(b"\n")
        shell.wait(lambda: (shell.home / "finished").exists(), "the handler")
        state = shell.state()
        equal((state["buffer"], state["postdisplay"], state["highlights"]), (b"echo hi", b"", b""))
        shell.exit()


def test_runs_and_records_only_what_was_typed():
    with Shell(history="print -r -- hidden\n") as shell:
        command = b"print -r -- hi"
        shell.send(command)
        shell.check_shown(command, b"dden")
        shell.screen_after(b"\x0c", b"READY> " + command + b"dden")
        raw = plain(shell.screen_after(b"\n", b"\nhi\r\n"))
        # The final redraw blanks the suggestion out of the accepted line, and nothing brings it back.
        assert re.search(rb"\x1b\[K| {4}", raw.split(b"\nhi")[0]) and b"dden" not in raw, raw
        shell.check_shown(b"")
        shell.run("fc -ln -2 > $ZDOTDIR/recent")
        source = f"{SOURCE}; print -n done > $ZDOTDIR/finished".encode()
        equal(shell.file("recent"), source + b"\n" + command + b"\n")


def test_reload_is_idempotent():
    # OTHER_PLUGIN's hooks must survive both loading and unloading.
    with Shell(before=OTHER_PLUGIN, load=False) as shell:
        shell.run("snapshot initial")
        # Widgets are wrapped before the next prompt, so each snapshot has a line of its own.
        shell.run(SOURCE)
        shell.run("snapshot loaded")
        shell.run("blood-zsh-unload")
        shell.run("snapshot unloaded")
        for _ in range(3):
            shell.run(SOURCE)
            shell.run("blood-zsh-unload")
        shell.run(f"repeat 25 {{ {SOURCE}; _blood-zsh-bind; blood-zsh-unload; ( : ) }}; snapshot unloaded-again")
        shell.run(SOURCE)
        shell.run("snapshot loaded-again")
        shell.run(SOURCE)
        shell.run("snapshot sourced-twice")
        shell.run("repeat 25 { zmodload -u blood_zsh; ( : ); zmodload blood_zsh }; snapshot remodloaded")
        for name in ("loaded-again", "sourced-twice", "remodloaded"):
            equal(shell.file(name), shell.file("loaded"))
        equal(shell.file("unloaded-again"), shell.file("unloaded"))
        # Unloading leaves the module_path entry and the settings, and restores the rest.
        initial, unloaded = (shell.file(name).decode().splitlines() for name in ("initial", "unloaded"))
        left = [line for line in unloaded if line not in initial 
                and not re.search("ZSH_(AUTOSUGGEST|HIGHLIGHT)_", line)]
        equal(left, [str(ROOT / "build")])
        equal([line for line in initial if line not in unloaded], [])

        # `disable` must not outlive the module that was loaded when it ran.
        shell.run("disable blood_suggest blood_highlight; zmodload -u blood_zsh; zmodload blood_zsh")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        shell.widget("blood-zsh-unload")
        state = shell.state()
        equal((state["postdisplay"], state["highlights"]), (b"", b""))
        shell.send(b"\x05\x1bf!")
        state = shell.state()
        equal((state["buffer"], state["postdisplay"], state["highlights"]), (b"echo hi!", b"", b""))
        shell.exit()


def test_works_under_any_user_options():
    for option in ("ksh_arrays", "posix_builtins", "sh_word_split", "no_unset", "err_return",
                   "warn_create_global", "ksh_glob", "err_exit"):
        # A plugin that loaded add-zle-hook-widget first decides which options that function runs under.
        for before, after in ((f"setopt {option}", ":"), (":", f"setopt {option}"),
                              (OTHER_PLUGIN, f"setopt {option}")):
            with Shell(before=before) as shell:
                shell.run(after)
                shell.send(b"echo hi")
                shell.check_shown(b"echo hi")
                shell.send(b"\x15no match\x06")
                shell.check_shown(b"no match", b"")
                shell.send(b"\x15")
                shell.run(f"blood-zsh-unload; {SOURCE}; blood-zsh-unload; {SOURCE}")
                shell.send(b"echo h")
                shell.check_shown(b"echo h")
                shell.send(b"\x1bf")
                shell.check_shown(b"echo hi ")
                shell.send(b"\x05")
                shell.check_shown(b"echo hi there everyone", b"", cursor=22)
                assert not re.search(rb"No such|not found|Usage|bad |parameter not set|created globally", shell.output), \
                    shell.output


def test_failures_do_not_end_the_shell():
    # With err_exit, a command that fails ends the shell, but no key or hook does so without this module.
    with Shell(before="for hook in pre-redraw finish; do eval \"zle-line-$hook() { [[ -n '' ]] && : }\"; "
                      "zle -N zle-line-$hook; done; unset hook; zle -A vi-backward-char zle-line-init; "
                      "bindkey -v; setopt err_exit") as shell:
        for loaded in True, False:
            for step in (":", ":") if loaded else ("zle -A vi-forward-char copy; bindkey -a l copy", "blood-zsh-unload"):
                shell.run(step)
                shell.send(b"q\x1bll")
                equal(shell.state()["buffer"], b"q")
                shell.send(b"ddi")
                for name in "clear", "fetch", "disable", "enable", "toggle", "toggle", "accept":
                    shell.widget(f"(( ! $+widgets[autosuggest-{name}] )) || zle autosuggest-{name}")
        shell.exit()


def test_a_failed_highlight_does_not_end_the_shell():
    # Other plugins call it outside of the glue's hooks, where err_exit counts.
    other = "; other() { _zsh_highlight }; zle -N other; bindkey '^Xo' other; setopt err_exit"
    with Shell(before=USE_FAULTY_BLOOD + other) as shell:
        shell.send(b"trap\x18o")
        equal(shell.state()["buffer"], b"trap")


def test_loads_before_zle_does():
    # In a .zshrc the glue runs before zsh loads ZLE itself.
    script = f"{shlex.quote(str(ROOT / 'zsh/blood-zsh.zsh'))}; print $? $+widgets[autosuggest-accept]"
    equal(run_script(f"zmodload -e zsh/zle && exit 9; source {script}"), (b"0 1\n", b""))


def test_a_failed_load_leaves_nothing():
    with Shell(load=False) as shell:
        shutil.copytree(ROOT / "zsh", shell.home / "clone/zsh")
        clone = pathlib.Path(os.path.realpath(shell.home / "clone"))

        def error():
            shell.run("source $ZDOTDIR/clone/zsh/blood-zsh.zsh 2> $ZDOTDIR/error; print -r -- $? "
                      "${(M)${(k)functions}:#*blood*} ${(M)${(k)parameters}:#ZSH_AUTO*} > $ZDOTDIR/failed")
            equal(shell.file("failed"), b"1\n")
            return shell.file("error").decode().splitlines()

        equal(error(), [f"blood-zsh: {clone}/build/blood_zsh.so is missing. Run {clone}/scripts/build.sh"])
        (clone / "build").mkdir()
        (clone / "build/blood_zsh.so").write_text("not a module")
        assert error()[-1].startswith("blood-zsh: cannot load into this zsh "), shell.file("error")


def test_loads_while_a_prompt_waits():
    # As zsh-defer and zinit's turbo mode do.
    with Shell(load=False) as shell:
        shell.run("late() { zle -F $1; exec {1}<&-; source $ZDOTDIR/glue.zsh; print -n done > $ZDOTDIR/finished }")
        (shell.home / "finished").unlink(missing_ok=True)
        shell.send(b"exec {fd}< <(:); zle -F $fd late\n")
        shell.wait(lambda: shell.file("finished") == b"done" if (shell.home / "finished").exists() else False, "the glue")
        shell.type(b"echo hi", b"\x05")
        shell.check_shown(b"echo hi there everyone", b"")


def test_disabled_builtins_stay_quiet():
    with Shell() as shell:
        shell.run("disable blood_highlight")
        shell.send(b"echo hi")
        state = shell.state()
        equal((state["postdisplay"], state["highlights"]),
              (b" there everyone", grey(b"echo hi", b" there everyone")))
        shell.send(b"\x15")
        shell.run("enable blood_highlight; disable blood_suggest")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi", b"")
        shell.send(b"\x15")
        shell.run("enable blood_suggest")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        assert b"not found" not in shell.output, shell.output


def test_unloading_the_module_alone_clears_the_display():
    with Shell() as shell:
        shell.send(b"echo hi")
        # The second memo only starts like this module's own.
        others = b"0 2 bold memo=other\n1 3 bold memo=blood-zsh-theme"
        shell.widget("region_highlight+=(%s)" % " ".join(f"'{line}'" for line in others.decode().split("\n")))
        # Redraws replace this module's regions and keep the other plugins'.
        equal(shell.state()["highlights"],
              others + b"\n" + regions(colours(b"echo hi")) + b"\n" + grey(b"echo hi", b" there everyone"))
        shell.widget("zmodload -u blood_zsh")
        # The glue is still installed, so typing also shows that it stays quiet.
        shell.send(b"!")
        state = shell.state()
        equal(state["buffer"], b"echo hi!")
        equal((state["postdisplay"], state["highlights"]), (b"", others))
        assert b"not found" not in shell.output, shell.output
        shell.exit()


EDGE_BUFFERS = (
    b" ", b"\x00", b"a\x00b c", b"\x1b[31m\x07", b"echo 'a\nb'\n", "h\u00e9\U0001fa78 e\u0301".encode(),
    "\u0083\u00a0".encode(), b"x" * (1 << 20),
)


def check_edges(shell, buffers, encoding="utf-8"):
    """Each buffer must reach Blood intact: only a history entry with the same bytes completes it."""
    for buffer in buffers:
        for entry, want in ((buffer[:-1] + b"\x01 near miss", b""), (buffer + b" tail\n\x00!", b" tail\n\x00!")):
            (shell.home / "entry").write_bytes(entry)
            shell.widget("print -rs -- \"$mapfile[$ZDOTDIR/entry]\"")
            shell.load_buffer(buffer)
            shell.check_shown(buffer, want, encoding=encoding, found="any")
            shell.load_buffer(b"")
            shell.check_shown(b"")


def test_edge_inputs():
    with Shell() as shell:
        check_edges(shell, EDGE_BUFFERS)
        shell.send(b"\x15echo \x16\x00")  # ^V^@ types a NUL
        shell.check_shown(b"echo \x00", found=[(0, 4, "fg=green")])
        # In a UTF-8 locale zsh drops or replaces malformed input, so ask it what it kept.
        for keys in (b"ab\xffcd", b"\xe2\x82 x"):
            shell.load_buffer(keys)
            shell.check_shown(shell.state()["buffer"], found="any")
            shell.send(b"\x15" + keys)
            shell.check_shown(shell.state()["buffer"], found="any")
        # A huge suggestion, shown and then accepted.
        huge = b"y" * 300000
        (shell.home / "entry").write_bytes(b"huge " + huge)
        shell.widget("print -rs -- \"$mapfile[$ZDOTDIR/entry]\"")
        shell.send(b"\x15huge")
        shell.check_shown(b"huge", b" " + huge)
        shell.send(b"\x05")
        shell.check_shown(b"huge " + huge, b"", found=[])  # the first word is far above the screen
        shell.exit()


def test_non_utf8_buffers():
    # Only a single-byte locale lets raw bytes into BUFFER unchanged.
    with Shell(locale="C") as shell:
        check_edges(shell, (b"\xff", b"\xc3", b"\xe2\x82 x", b"ec\xffho \xfe\x80", b"\x83\xa0\xa2",
                            bytes(range(256)), b"\x00\xff" * (1 << 15)), encoding="latin-1")
        shell.widget("print -rs -- $'ec\\xffho \\xfe'")
        shell.send(b"\x15ec\xffh")
        shell.check_shown(b"ec\xffh", b"o \xfe", encoding="latin-1", found=[(0, 4, "fg=red,bold")])
        shell.exit()


def test_never_executes_or_records_the_buffer():
    attack = b"$(touch pwned) `touch pwned` <(touch pwned) ${pwned::=1} $((pwned=1)); touch pwned"
    history = HISTORY + attack.decode() + " # old\n"
    with Shell(history=history) as shell:
        before = shell.state()["past"]
        for size in range(1, len(attack) + 1):
            shell.send(attack[size - 1:size])
        inner = (("`", "fg=magenta"), ("touch", "fg=green"), (" pwned", None), ("`", "fg=magenta"), (" ", None),
                 ("<(", "fg=magenta"), ("touch", "fg=green"), (" pwned", None), (")", "fg=magenta"))
        found = look(("$(touch pwned)", "fg=red,bold"), (" ", None), *inner,
                     (" ${pwned::=1} $((pwned=1)); ", None), ("touch", "fg=green"))
        shell.check_shown(attack, b" # old", found=found)
        shell.send(b"\x15$(touch")  # now the attack is in the suggestion
        shell.check_shown(b"$(touch", attack[7:] + b" # old", found=[(0, 7, "fg=red,bold")])
        shell.send(b"\x1bf")
        shell.check_shown(b"$(touch ", attack[8:] + b" # old", found=[(0, 8, "fg=red,bold")])
        shell.send(b"\x05")
        shell.check_shown(attack + b" # old", b"", found=found)
        equal(shell.state()["past"], before)
        shell.interrupt()  # abandons the line
        equal(shell.state()["past"], before)
        shell.run("print -rn -- ${+pwned} > $ZDOTDIR/is-set")
        equal(shell.file("is-set"), b"0")
        equal(list(shell.work.iterdir()), [])
        equal(shell.file("history").decode(), history)


GREEN, RED, YELLOW, BLUE, MAGENTA = "fg=green", "fg=red,bold", "fg=yellow", "fg=blue", "fg=magenta"
PATHS = "mkdir sub; : > sub/file; : > 'a b'; run-me() {}; alias ll='ls -l' bad=nope"


def test_highlights_what_is_typed():
    lines = (
        # commands and builtins
        look(("ls", GREEN), (" -l x", None)), look(("echo", GREEN), (" x", None)), look(("run-me", GREEN), (" x", None)),
        look(("/bin/ls", GREEN), (" x", None)), look(("ls", GREEN), (" | ", None), ("echo", GREEN), (" && ", None), ("cd", GREEN)),
        look(("if", YELLOW), (" ", None), ("ls", GREEN), ("; ", None), ("then", YELLOW), (" ", None), ("nope", RED)),
        look(("sudo", "fg=green,underline"), (" -u root ", None), ("ls", GREEN)),
        # unknown commands, and an alias of one
        look(("nope", RED), (" x", None)), look(("ls", GREEN), ("; ", None), ("nope", RED)), look(("bad", RED), (" x", None)),
        look(("ll", GREEN), (" x", None)),
        # strings
        look(("echo", GREEN), (" ", None), ("'c d'", YELLOW), (" ", None), ('"c d"', YELLOW), (" ", None), ("$'c d'", YELLOW)),
        look(("echo", GREEN), (" ", None), ("'a", YELLOW)), look(("echo", GREEN), (" ", None), ('"a', YELLOW)),
        look(("echo", GREEN), (" ", None), ('"a $HOME"', YELLOW, (3, 8, "fg=cyan"))),
        # paths, and the beginning of one
        look(("ls", GREEN), (" ", None), ("sub", "underline"), (" x ", None), ("sub/file", "underline")),
        look(("ls", GREEN), (" ", None), ("a\\ b", "underline"), (" ", None), ("'a b'", "underline", (0, 5, YELLOW))),
        look(("ls", GREEN), (" ", None), ("sub/f", "underline")), look(("ls", GREEN), (" sub/f x", None)),
        look(("ls", GREEN), (" sub/x", None)), look(("ls", GREEN), (" ", None), ("~", "underline"), (" x", None)),
        # the rest
        look(("ls", GREEN), (" ", None), ("*", BLUE), (".c", None)), look(("a=b ", None), ("ls", GREEN), (" x ", None), (">", YELLOW), (" y", None)),
        look(("echo", GREEN), (" ", None), ("$(", MAGENTA), ("nope", RED), (")", MAGENTA)),
        look(("echo", GREEN), (" ", None), ("!!", BLUE), (" é ", None), ("'é'", YELLOW), (" ", None), ("sub", "underline")),
    )
    texts = (
        "ls -l x", "echo x", "run-me x", "/bin/ls x", "ls | echo && cd", "if ls; then nope", "sudo -u root ls",
        "nope x", "ls; nope", "bad x", "ll x", "echo 'c d' \"c d\" $'c d'", "echo 'a", 'echo "a', 'echo "a $HOME"',
        "ls sub x sub/file", "ls a\\ b 'a b'", "ls sub/f", "ls sub/f x", "ls sub/x", "ls ~ x",
        "ls *.c", "a=b ls x > y", "echo $(nope)", "echo !! é 'é' sub",
    )
    equal(len(texts), len(lines))
    with Shell(before=PATHS, history="") as shell:
        for text, found in zip(texts, lines):
            for key in text:  # each one gets its own redraw
                shell.send(key.encode())
            shell.check_shown(text.encode(), b"", found=found)
            shell.send(b"\x15")
        # What the user sees.
        shell.send(b"nope 'a' sub; ls")
        raw = shell.screen_after(b"\x0c", b"READY> nope 'a' sub; ls")
        for colour, text in ((b"31", b"nope"), (b"33", b"'a'"), (b"4", b"sub"), (b"32", b"ls")):
            assert re.search(rb"\x1b\[" + colour + rb"m(\x1b\[1m)?" + text + rb"\x1b\[", raw), (text, raw)


def test_highlights_follow_the_shell():
    # Nothing that the shell once said may stay when it changes.
    with Shell(history="") as shell:
        for change, line, found in (
                (":", "later x", [(0, 5, RED)]), ("later() {}", "later x", [(0, 5, GREEN)]),
                ("unfunction later; alias later=nope", "later x", [(0, 5, RED)]),
                ("alias later=ls", "later x", [(0, 5, GREEN)]), ("unalias later", "later x", [(0, 5, RED)]),
                ("mkdir bin; print > bin/later; chmod +x bin/later; path+=($PWD/bin)", "later x", [(0, 5, GREEN)]),
                ("path[-1]=()", "later x", [(0, 5, RED)]), ("alias -g later=x", "ls later x", [(0, 2, GREEN), (3, 8, "fg=cyan")]),
                (":", "ls # x", [(0, 2, GREEN)]), ("setopt interactive_comments", "ls # x", [(0, 2, GREEN), (3, 6, "fg=black,bold")]),
                ("ZSH_HIGHLIGHT_STYLES[command]=fg=214 ZSH_HIGHLIGHT_STYLES[path]=none", "ls bin x", [(0, 2, "fg=214")]),
                ("ZSH_HIGHLIGHT_STYLES[path]=bold", "ls bin x", [(0, 2, "fg=214"), (3, 6, "bold")]),
                ("ZSH_HIGHLIGHT_MAXLENGTH=7", "ls bin x", []), ("ZSH_HIGHLIGHT_MAXLENGTH=8", "ls x", [(0, 2, "fg=214")])):
            shell.run(change)
            shell.send(line.encode())
            shell.check_shown(line.encode(), b"", found=found)
            shell.send(b"\x15")


def test_highlights_continued_and_finished_lines():
    with Shell(before=PATHS, history="") as shell:
        shell.screen_after("echo 'à\n".encode(), b"quote> ")  # zsh stores the second byte of `à` as two
        shell.send(b"b' sub nope")  # still in the quotes that began on the line before
        shell.check_shown(b"b' sub nope", b"", found=[(0, 2, YELLOW), (3, 6, "underline")])
        shell.interrupt()
        # What could become a path means nothing any more once the line is done, so zsh draws it again.
        shell.send(b"echo su")
        shell.check_shown(b"echo su", b"", found=[(0, 4, GREEN), (5, 7, "underline")])
        starts = shell.output.count(ZLE_STARTED)
        raw = shell.screen_after(b"\n", b"\nsu\r\n")
        assert re.search(rb"\x08\x08\x1b\[24ms(\x1b\[24m)?u\r", raw), raw
        shell.wait_for_zle(starts)
        # These keys come together, so the line gets its colours only at the end, when the next key is waiting.
        raw = shell.screen_after(b"echo su\n:", b"\nsu\r\n")
        assert b"\x1b[32me" in raw, raw


def drawn(shell, keys, text):
    """The look of each character of `text` once it is on the screen, which ^L among the `keys` has cleared."""
    off = {"0": "1 4 7 31 32 33 34 41", "24": "4", "27": "7", "39": "31 32 33 34", "49": "41"}
    start = len(shell.output)
    shell.send(keys.encode())

    def looks():
        _, cleared, screen = shell.output[start:].rpartition(b"\x1b[2J")
        line, found, now = "", [], set()
        for code, char in re.findall(r"\x1b\[(?:(\d+)m|\d*[A-Z])|([^\x00-\x1f])", screen.decode(errors="ignore")):
            if char:
                line += char
                found.append(now)
            elif code:
                now = now - set(off[code].split()) if code in off else now | {code}
        at = line.rfind(text)
        return cleared and at >= 0 and found[at:at + len(text)]
    return shell.wait(looks, text)


# ^X l: what ZLE has drawn. ^X d can draw it again first.
LOOK = "look() { print -rl -- \"$BUFFER\" $region_highlight > $ZDOTDIR/look }; zle -N look; bindkey '^Xl' look"


def test_no_colours_while_a_key_waits():
    # ^X waits for another key, and without one ZLE does not redraw the line again. ZLE would stretch the
    # last of the old colours over what is typed.
    other = "'0 1 bold memo=other'"  # this one is not the module's to remove
    with Shell(before=LOOK, history="nope 'a' b\n") as shell:
        for typed, keys, line in (("ls /tmp x", b"\x1b[A" * 3 + b"\x18", "nope 'a' b"),
                                  ("ls /tmp", b" y\x18", "ls /tmp y"), ("", b"ls 'x' s\x18", "ls 'x' s")):
            shell.send(typed.encode())
            shell.state()
            shell.widget(f"region_highlight=( ${{region_highlight:#*=other}} {typed and other} )")
            shell.settle(keys)
            shell.send(b"l")
            shell.wait(lambda: (shell.home / "look").exists(), "the regions")
            shell.state()
            equal(shell.file("look").decode().split(), (line + " " + (typed and other.strip("'"))).split())
            (shell.home / "look").unlink()
            shell.send(b"\x15")


def test_highlights_only_what_can_be_seen():
    # ZLE compares each character that it draws with each region: a key took 55 ms in 1,000 such lines.
    row = "ls 'é' nope\n"
    with Shell(history="") as shell:
        shell.load_buffer((row * 300).encode())
        for at in (300, 100, 0):  # the rows above the cursor
            shell.widget(f"CURSOR={at * len(row)}")
            seen = {int(entry.split()[0]) // len(row) for entry in shell.state()["highlights"].splitlines()}
            equal(seen, set(range(max(at - 100, 0), min(at + 101, 300))))


def test_prefixes_that_no_file_has():
    with Shell(before="mkdir d; print > d/.run; chmod +x d/.run", history="") as shell:
        for line, change, more, found in (
                ("ls zz", ":", "z", [(0, 2, GREEN)]),
                ("ls zz", ": > zzz-file", "z", [(0, 2, GREEN), (3, 6, "underline")]),
                ("./d/", ":", ".r", [(0, 6, "underline")]),        # `*` does not match .run, but `.r*` does
                ("ls zzzz", "cd d; : > zzzzz", "z", [(0, 2, GREEN), (3, 8, "underline")]),
                ("./no", ": > note", "", [(0, 4, RED)]), ("ls ./no", ":", "", [(0, 2, GREEN), (3, 7, "underline")]),
                ("..", ":", "/d/.r", [(0, 7, "underline")]),       # no file starts with `..` but that itself
                ("ls ./q", "touch -r . ../old; : > qqq; touch -r ../old .", "q", [(0, 2, GREEN), (3, 7, "underline")])):
            shell.send(line.encode())
            shell.state()
            shell.widget(change)
            shell.send(more.encode())
            shell.check_shown((line + more).encode(), b"", found=found)
            shell.send(b"\x15")


def test_searching_for_files_stays_in_the_directory():
    # For a path this long, zsh changes to its directory. The shell must not run the next command there.
    deep = "d=${(l:225::a:)}; repeat 4; do mkdir $d; cd $d; done; : > $d; cd ../../../.."
    with Shell(before=deep, history="") as shell:
        shell.send(b"ls " + (b"a" * 225 + b"/") * 4 + b"a")
        shell.check_shown(b"ls " + (b"a" * 225 + b"/") * 4 + b"a", b"", found=[(0, 2, GREEN), (3, 908, "underline")])
        shell.widget("/bin/pwd -P > $ZDOTDIR/pwd")
        equal(shell.file("pwd").decode().strip(), str(shell.work.resolve()))


def test_other_hooks_see_the_line_as_it_is_drawn():
    # zsh-autocomplete saves the display in this hook and brings it back later. Others change the line.
    hook = ("hook() { [[ $BUFFER != ls ]] || (( seen++ )) || saved=( $region_highlight ); "  # at the first redraw
            "[[ $BUFFER != lss ]] || BUFFER=ls CURSOR=2 }; zle -N zle-line-pre-redraw hook")
    with Shell(before=f"{hook}; {LOOK}", history="ls here\n") as shell:
        shell.send(b"ls")  # red until the last key
        shell.state()
        shell.widget("print -rl -- $saved > $ZDOTDIR/saved")
        equal(shell.file("saved").strip(), regions([(0, 2, GREEN)]) + b"\n" + grey(b"ls", b" here"))
        shell.settle(b"\x15x")
        shell.settle(b"\x7flss")
        shell.send(b"\x18l")
        shell.wait(lambda: (shell.home / "look").exists(), "the regions")
        shell.state()
        equal(shell.file("look").strip(), b"ls\n" + regions([(0, 2, GREEN)]) + b"\n" + grey(b"ls", b" here"))


def test_other_plugins_can_ask_for_highlights():
    # zsh-history-substring-search does it like this, and draws the line before ZLE's hooks run.
    plugin = "other() { BUFFER=\"nope 'x'\"; _zsh_highlight; print -rl -- $region_highlight > $ZDOTDIR/drawn }; zle -N other; bindkey '^Xo' other"
    with Shell(before=f"_zsh_highlight() {{ local x; : stand-in }}; alias local='local -x'; {plugin}", history="") as shell:
        shell.send(b"ls")
        shell.state()
        shell.screen_after(b"\x18o", b"nope 'x'")
        equal(shell.file("drawn").rstrip(), regions([(0, 4, RED), (5, 8, YELLOW)]))
        shell.send(b"\x15")
        for before, after in ((":", b"local x\n\t: stand-in"), ("unfunction _zsh_highlight", b""), ("unfunction _zsh_highlight other", b"none")):
            shell.run(f"blood-zsh-unload; {before}; {SOURCE}; blood-zsh-unload; "
                      "print -r -- ${${functions[_zsh_highlight]-none}##[[:space:]]#} > $ZDOTDIR/left")
            equal(shell.file("left").strip(), after)
            shell.run(SOURCE)


def test_history_widgets_of_other_plugins_draw_no_old_suggestion():
    # zsh-history-substring-search calls _zsh_highlight, draws the line itself, and then waits for a key.
    up = ("up() { BUFFER='echo hi there everyone'; _zsh_highlight; print -rl -- \"[$POSTDISPLAY]\" \"${region_highlight[@]}\" > $ZDOTDIR/drawn }; "
          "zle -N history-substring-search-up up; bindkey '^Xo' history-substring-search-up; ")
    for options in "", "setopt err_exit", "setopt ksh_arrays", "setopt sh_word_split no_unset":
        with Shell(before=up + options) as shell:
            for typed in b"echo hi", b"nothing like it":  # with a suggestion, and without
                shell.send(b"\x15" + typed)
                shell.state()
                shell.send(b"\x18o")
                equal(shell.state()["buffer"], b"echo hi there everyone")
                equal(shell.file("drawn"), b"[]\n0 4 fg=green memo=blood-zsh\n")
    with Shell(before=up) as shell:
        shell.run("unset ZSH_AUTOSUGGEST_CLEAR_WIDGETS")
        shell.send(b"echo hi")
        shell.state()
        shell.send(b"\x18o")
        equal(shell.state()["buffer"], b"echo hi there everyone")
        assert b"bad math" not in shell.output, shell.output[-300:]


def test_loads_whatever_the_user_has_set():
    # The global alias is from the README of bat. It must not end up in the functions of the glue.
    aliases = "alias -g -- -h='-h 2>&1 | head -3'; alias zle=false local=false emulate=false unfunction=false"
    for setup in (aliases, "setopt csh_junkie_quotes sh_glob ignore_braces", "disable -p '*' '('", "setopt glob_subst no_match",
                  "setopt force_float all_export"):
        with Shell(before="zsh_directory_name() { : > $ZDOTDIR/ran }; " + setup, history="echo hi there\n") as shell:
            shell.send(b"echo hi")
            shell.check_shown(b"echo hi", b" there", found=[(0, 4, GREEN)])
            raw = plain(shell.screen_after(b"\n", b"\nhi\r\n"))
            equal(raw.count(b"\n"), 2)
            shell.send(b"nope")
            shell.check_shown(b"nope", b"", found=[(0, 4, RED)])
            shell.send(b"\x15")
            shell.run("env | grep -c _blood > $ZDOTDIR/exported")
            equal(shell.file("exported").strip(), b"0")
            shell.send(b"~[x]/y")
            shell.check_shown(b"~[x]/y", b"", found=[(0, 6, RED)])
            assert not (shell.home / "ran").exists()


def test_other_locales():
    for locale, encoding in (("zh_CN.GB18030", "gb18030"), ("ja_JP.eucJP", "euc_jp"), ("en_US.ISO8859-1", "latin-1")):
        with Shell(before=PATHS, locale=locale, history="") as shell:
            text = "é" if encoding == "latin-1" else "中文"
            line = f"echo '{text}' sub"
            shell.send(line.encode(encoding))
            end = 7 + len(text)
            shell.check_shown(line.encode(encoding), b"", encoding=encoding,
                              found=[(0, 4, GREEN), (5, end, YELLOW), (end + 1, end + 4, "underline")])


def test_lines_that_hurt_zsh():
    # Each of these made the shell hang or crash, and the first four still crash the original.
    doubling = "for i in {1..40}; do alias a$i=\"a$((i + 1)); a$((i + 1))\"; done; alias ls='ls -G'"
    with Shell(before=doubling, history="") as shell:
        for line in (b'"' + b"a" * 16349 + b"<", b"echo `" + b"a" * 8200 + b"\\", b'echo "' + b"x" * 9000 + b' $(ls)"',
                     b"ls " + b"/" * 17000 + b"x", b"echo " + b"(1) $((" * 40 + b"x" + b"(1) ) )" * 40, b"a1",
                     b"$x " + b"[--(#e) ]]$((" * 26 + b"x" + b"(#e) ) )" * 26):
            started = time.monotonic()
            shell.load_buffer(line)
            shell.check_shown(line, b"", found="any")
            assert time.monotonic() - started < 5, line[:40]  # most take some milliseconds, the last two 0.2 s
            shell.send(b"\x15")
        # Some take seconds, but ^C stops them: here a round with questions about many beginnings of commands,
        # and then a search in many files for many words.
        shell.load_buffer(b")$( " * 4000 + b"foo~()")
        started = time.monotonic()
        shell.interrupt()
        assert time.monotonic() - started < 1
        shell.run("mkdir many; cd many; : > file-{1..4000}; words=( word-{1..15000} )")
        shell.send(b"$words")
        shell.interrupt()
        shell.send(b"echo ok")
        shell.check_shown(b"echo ok", b"", found=[(0, 4, GREEN)])


def test_a_parameter_of_many_words():
    with Shell(before="words=( {1..1500} )", history="") as shell:
        shell.send(b"echo; $words")
        shell.check_shown(b"echo; $words", b"", found=[(0, 4, GREEN), (6, 12, RED)])


def test_what_zle_highlights_stays_visible():
    # A shell without this module says what that is. Here the text has colours as well: green and yellow.
    one, rows = "echo 'é é'", "echo 'é\x16\nüü ü\x16\nö ö\x16\nä'"
    marks = [(line + keys + "\x0c", line.replace("\x16\n", "")) for line, keys in (
        (one, "\0\x02\x02\x02"), (one, "\x01\0\x06\x06\x06"),               # regions on both sides of the cursor
        (one, "\x18\x1bhvhh"), (one, "\x18\x1bv0"),                         # visual mode
        (rows, "\x18\x1bkV"), (rows, "\x18\x1bkVk"), (rows, "\x18\x1bkkVj"))]  # visual line mode
    marks += (("\x0c\x1b[200~" + one + "\x1b[201~", one), (one + "\x17\x17\x0c\x19", one),  # pasted and yanked
              ("\x12é o\x0c", "echo 'é one' two"), ("ls é\t\x0c", "ls é-dir/"))  # a search and a completion
    before = "bindkey '^@' set-mark-command '^X^[' vi-cmd-mode; mkdir é-dir; typeset -A ZSH_HIGHLIGHT_STYLES=(path fg=yellow)"
    history = "echo 'é one' two\n"
    with Shell(before, load=False, history=history) as bare, Shell(before, history=history) as shell:
        for each in bare, shell:
            each.screen_after("true à &&\n".encode(), b"cmdand> ")
        for setting in ("", "region:bold paste:underline isearch:standout suffix:standout", "none", "region:bold none",
                        "none region:underline paste:none", "region:bold region:underline isearch:fg=blue suffix:bg=red"):
            for keys, text in marks:
                looks = []
                for each in bare, shell:
                    each.widget(f"zle_highlight=({setting}) HISTNO=$HISTCMD BUFFER= REGION_ACTIVE=0; zle -K main")
                    looks.append(drawn(each, keys, text))
                assert "32" in looks[1][0], (setting, keys, looks[1])
                equal((setting, keys, [seen - {"32", "33"} for seen in looks[1]]), (setting, keys, looks[0]))


def test_highlighting_runs_nothing():
    traps = ("; ".join(f"{name}() {{ : > $ZDOTDIR/work/{name} }}" for name in
             ("touch", "zsh_directory_name", "command_not_found_handler", "gone", "TRAPZERR", "TRAPDEBUG_")) +
             "; danger='$(touch x)'; index='x[$(touch x)]'; autoload -Uz never-loaded; alias run='touch x;'")
    lines = (
        "$(touch x) `touch x` =(touch x) >(touch x) <(touch x)", "echo ${(e)danger} ${x:-$(touch x)} ${x[$(touch x)]}",
        "$danger $index ~[touch] ~[x]/y", "echo $((x[$(touch x)])) $[$(touch x)] ${${(P)danger}}", "ls *(e:'touch x':) *(+touch) (#q*(e.touch x.))",
        "echo \"$(touch x) `touch x` ${x:=1}\" $'$(touch x)'", "never-loaded; run; gone $aliases[run] ${parameters}", "x=$(touch x) y=(`touch x`) z[$(touch x)]=1",
        "cat <<$(touch x)", "[[ -n $(touch x) && a == $(touch x)* ]]", "=touch =(touch) ~touch ~+$(touch x)", "((x=1, y=$(touch x)))",
        "ls > $(touch x) 2>&$(touch x)", "f() { touch x }; for i in $(touch x); do touch; done", "!touch !{touch} !!:s/a/$(touch x)/",
    )
    with Shell(before=traps, history="") as shell:
        before = shell.state()["past"]
        shell.widget("{ setopt; typeset + | grep -v _blood; print $errflag $? } > $ZDOTDIR/before")
        for line in lines:
            for key in line:
                shell.send(b"\x16!" if key == "!" else key.encode())
            shell.check_shown(line.encode(), b"", found="any")
            shell.widget("blood_highlight; print -rn -- $? > $ZDOTDIR/status")
            equal(shell.file("status"), b"0")
            shell.send(b"\x15")
        shell.widget("{ setopt; typeset + | grep -v _blood; print $errflag $? } > $ZDOTDIR/after")
        equal(shell.file("after"), shell.file("before"))
        equal(shell.state()["past"], before)
        equal(list(shell.work.iterdir()), [])


def test_expensive_lines_stay_fast():
    # The first ones overflow the stack of zsh's own lexer, or keep it busy for minutes. They get no colours.
    lines = ["$[" * 75000, '"${' * 100000, "$(" * 50000, "((" * 20000, "(" * 20000 + "]x" * 10000, "$((" * 5000, "echo " + '"$(ls ' * 3000,
             "echo " + "$(ls " * 2000 + ")" * 2000,
             "`" * 20001, "echo " + "<(ls " * 3000, "[[ " * 20000, "{ " * 20000, "if " * 20000, "echo " + "${" * 20000,
             "echo " + "\\" * 60001, "; ".join(f"c{number}" for number in range(10000)), "echo " + "{a,b" * 20000,
             "echo " + "$(ls x) " * 10000, "cat <<x\n" * 5000, "echo " + "*" * 60000, "echo " + "[[:a" * 20000, "$[" * 20000]
    with Shell(history="") as shell:
        for line in lines:
            shell.load_buffer(line.encode())
            started = time.monotonic()
            shell.check_shown(line.encode(), b"", found="any")
            assert time.monotonic() - started < 5, line[:20]
        shell.send(b"\x15echo hi")
        shell.check_shown(b"echo hi", b"")
        shell.exit()


def test_highlights_long_and_deep_lines():
    call = ("ls", GREEN), (" ", None), ("$(", MAGENTA)
    lines = (
        (("echo", GREEN), (" $((1 + 2))" * 500, None)),
        (*call, ("ls", GREEN), (")", MAGENTA), (" " + "x" * 30000, None)),
        (*call * 20, ("ls", GREEN), *((")", MAGENTA),) * 20),
    )
    with Shell(before="alias l='ls -l -a -F -h -I a -I b -I c'", history="") as shell:
        shell.load_buffer(b"l x\n" * 3000)
        assert len(shell.state()["highlights"].splitlines()) == 101  # those of the first rows
        for parts in lines:
            line = "".join(text for text, _ in parts).encode()
            shell.load_buffer(line)
            shell.check_shown(line, b"", found=look(*parts))


def test_highlights_waiting_keys_together():
    # Highlighting a long line takes time, and nobody sees the redraws before the last one.
    with Shell(before="blood_highlight() { (( ++calls )); builtin blood_highlight }", history="") as shell:
        for typed, pushed in (b"x" * 50, b""), (b"", b"x" * 50):  # `zle -U` pushes keys
            shell.widget(f"calls=0; zle -U '{pushed.decode()}'")
            shell.send(typed)
            shell.check_shown(b"x" * 50, b"", found=[(0, 50, RED)])
            shell.widget("print -rn -- $calls > $ZDOTDIR/calls; BUFFER=")
            assert int(shell.file("calls")) < 10, shell.file("calls")


def test_highlighting_gives_back_what_it_borrows():
    # While zsh reads the line for the highlighter, it prints no errors and is not in the user's emulation.
    with Shell(history="") as shell:
        shell.run("emulate sh")
        shell.run("emulate > $ZDOTDIR/emulation")
        equal(shell.file("emulation"), b"sh\n")
        shell.screen_after(b": ${none?of these}\n", b"zsh: none: of these")
        shell.run("emulate zsh; disable -p '*'")
        shell.run("disable -p > $ZDOTDIR/patterns")
        equal(shell.file("patterns"), b"'*'\n")


def test_statuses_and_untouched_namesakes():
    names = "BUFFER=mine POSTDISPLAY=mine region_highlight=(mine)"
    probe = "blood_suggest; a=$?; blood_highlight; print -rn -- $a $? $POSTDISPLAY $region_highlight > $ZDOTDIR/"
    with Shell() as shell:
        shell.run(probe + "unset")
        equal(shell.file("unset"), b"2 2")
        shell.widget("unset _blood_zsh_latest; blood_suggest; print -rn -- $+_blood_zsh_latest > $ZDOTDIR/glueless; "
                     "typeset -ga _blood_zsh_latest=('')")
        equal(shell.file("glueless"), b"0")  # the variable belongs to the glue; the module never creates it
        shell.run(f"{names}; {probe}global; unset BUFFER POSTDISPLAY region_highlight")
        equal(shell.file("global"), b"2 2 mine mine")
        shell.run("zmodload zsh/param/private")  # on its own line, so that `private` parses arrays below
        shell.run(f"() {{ private {names}; {probe}private }}")
        equal(shell.file("private"), b"2 2 mine mine")
        # Completion widgets see ZLE's parameters read-only.
        shell.run(f"in-completion() {{ {probe}completion }}; zle -C in-completion complete-word in-completion")
        shell.send(b"echo hi")
        shell.widget("zle in-completion")
        equal(shell.file("completion")[:3], b"2 2")
        shell.widget("region_highlight=(); unset BUFFER; " + probe + "no-buffer")
        equal(shell.file("no-buffer"), b"3 0")  # no entry to suggest
        shell.send(b"echo hi")  # unsetting BUFFER emptied the line
        shell.widget("region_highlight=(); " + probe + "widget")
        equal(shell.file("widget"), b"0 0  there everyone " + regions(colours(b"echo hi")))
        shell.check_shown(b"echo hi")


def test_blood_failures_clear_the_display():
    # The second hook must still run after a failure in this module's own.
    before = USE_FAULTY_BLOOD + "; others=0; other-hook() { (( others++ )); return 0 }"
    with Shell(before=before) as shell:
        shell.run("autoload -Uz add-zle-hook-widget; add-zle-hook-widget line-pre-redraw other-hook")
        for fault in (b"trap here", b"refuse here", b"long here", b"more here", b"asks here", b"cuts here", b"enter"):
            shell.run("unset BLOOD_FAULT")
            shell.load_buffer(b"fine")
            shell.widget("region_highlight+=('0 1 bold')")
            state = shell.state()
            equal((state["postdisplay"], state["highlights"]),
                  (b" fine", b"0 1 bold\n0 4 underline memo=blood-zsh\n" + grey(b"fine", b" fine")))
            if fault == b"enter":
                shell.widget("export BLOOD_FAULT=enter; BUFFER='enter here'")
            else:
                shell.load_buffer(fault)
            state = shell.state()
            equal((state["postdisplay"], state["highlights"]), (b"", b"0 1 bold"))
            shell.widget("blood_suggest; a=$?; blood_highlight; print -rn -- $a $? > $ZDOTDIR/statuses; "
                         "others=0")
            equal(shell.file("statuses"), b"1 1")
            shell.widget("print -rn -- $(( others > 0 )) > $ZDOTDIR/others")
            equal(shell.file("others"), b"1")
            shell.send(b"\x15")
        assert b"GARBAGE" not in shell.output
        shell.exit()


def test_refuses_another_zsh_version():
    path = shlex.quote(str(ROOT / "build"))
    out, err = run_script(f"module_path+=({path}); ZSH_VERSION=5.8; zmodload blood_zsh; print $? $+builtins[blood_suggest]")
    equal(out, b"1 0\n")
    assert b"built for zsh" in err, err


def survives_signals(trap, interval, history, command, buffer=b"echo hi", check="true"):
    """Signals zsh only while it runs the builtins: 5.9 itself can crash if a trap runs as a widget starts."""
    with Shell(history=history, before=f"HISTSIZE=5000; fc -R; TRAPUSR1() {{ {trap} }}") as shell:
        shell.send(buffer)
        shell.state()
        started, finished = shell.home / "started", shell.home / "finished"
        finished.unlink()
        (shell.home / "snippet").write_text("typeset -F SECONDS=0; : > $ZDOTDIR/started; "
                                            f"while (( SECONDS < 1.5 )); do {command}; done; "
                                            f"{check}; print -n $? > $ZDOTDIR/checked")
        shell.send(b"\x18e")
        shell.wait(started.exists, "the loop")
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            os.kill(shell.pid, signal.SIGUSR1)
            pid, status = os.waitpid(shell.pid, os.WNOHANG)
            if pid:
                shell.pid = None  # there is nothing left to kill
                raise AssertionError(f"zsh ended with status {status}")
            time.sleep(interval)
        shell.wait(finished.exists, "the end of the loop")
        equal(shell.file("checked"), b"0")
        shell.send(b"!")
        equal(shell.state()["buffer"], buffer + b"!")
        shell.exit()


def test_survives_traps_that_allocate():
    # The trap must not fork: zsh 5.9 itself hangs if a trap forks while a builtin flushes its output.
    survives_signals("x=(${(s::)PATH}) y=$PATH$PATH", 0.0003, HISTORY, "blood_suggest; blood_highlight")


def test_survives_traps_that_free_the_history():
    # The trap drops every entry, overwrites the freed memory with strings of the same size, and reads
    # the history back. Every entry matches and is ignored, so the lookup calls zsh's pattern matcher,
    # which runs queued traps, on each of many pages.
    trap = "local n=({1..2500}); HISTSIZE=1; junk=(${(r:88::A:)n}); HISTSIZE=5000; fc -R"
    history = "".join(f"echo hi {n} {'x' * 180} secret\n" for n in range(2000))
    survives_signals(trap, 0.007, history, "ZSH_AUTOSUGGEST_HISTORY_IGNORE='*secret' blood_suggest")


def test_traps_do_not_disturb_the_ignore_pattern():
    # The trap uses zsh's pattern matcher itself, in the middle of a match that takes milliseconds.
    history = "git add " + " ".join(f"src/a/b{n}.c" for n in range(9)) + "\n"
    survives_signals("[[ $PATH$PWD == (#b)(*)/(*)[a-z](*) ]]", 0.0003, history,
                     "ZSH_AUTOSUGGEST_HISTORY_IGNORE='*/*/*/*(.c|:)' blood_suggest; [[ -z $POSTDISPLAY ]] || (( ++shown ))",
                     buffer=b"git", check="(( ! shown ))")


def test_an_interrupted_lookup_leaves_nothing_behind():
    # The lookup takes about a millisecond, so many of the signals arrive during it.
    history = "echo hi there everyone\n" + "".join(f"hay {n:05} {'x' * 60}\n" for n in range(30000))
    before = ("HISTSIZE=50000 SAVEHIST=0; fc -R; TRAPUSR1() { print -n done > $ZDOTDIR/finished; return 1 }; "
              "edit() { zle recursive-edit; BUFFER=; print -n done > $ZDOTDIR/finished }; "
              "zle -N edit; bindkey '^Xg' edit")
    choose = random.Random(1)
    with Shell(history=history, before=before) as shell:
        finished = shell.home / "finished"

        def interrupt(send_signal):
            finished.unlink()
            shell.send(b"e")
            time.sleep(choose.random() * 0.002)
            send_signal()
        for _ in range(60):
            interrupt(lambda: os.kill(shell.pid, signal.SIGUSR1))
            shell.wait(finished.exists, "the trap")
            shell.send(b"cho hi")
            buffer = shell.state()["buffer"]
            assert buffer.endswith(b"ho hi"), buffer  # zsh itself may drop the keys that the trap interrupts
            shell.check_shown(buffer, b" there everyone" if buffer == b"echo hi" else b"")
            shell.send(b"\x15")
        for _ in range(60):
            shell.send(b"\x18g")
            shell.state()  # once this returns, recursive-edit is running
            interrupt(lambda: shell.send(b"\x03"))
            # zsh notices some of these only at the next key (see Shell.interrupt) and, with or without
            # this module, loses about one in a thousand that arrive while shell code runs.
            for nudge in b"", b" ", b"\x03", b" ":
                if not finished.exists():
                    shell.send(nudge)
                deadline = time.monotonic() + 0.3
                while not finished.exists() and time.monotonic() < deadline:
                    shell.pump()
            assert finished.exists(), shell.output[-600:]
            shell.send(b"\x15 ")
            shell.check_shown(b" ", b"")
            shell.send(b"\x15")


def test_does_not_leak():
    def growth_kib(shell, command, times):
        def resident():
            return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(shell.pid)]))
        shell.widget(f"repeat 2000 {command}")
        sizes = [resident()]
        for _ in range(2):  # a leak grows every time, unlike the memory that zsh once takes and keeps
            shell.widget(f"repeat {times} {command}")
            sizes.append(resident())
        return min(sizes[1] - sizes[0], sizes[2] - sizes[1])

    # Losing one 16-byte block per call would cost about 780 KiB for the builtins, 160 for the redraw.
    checks = (("blood_suggest", 50000, 300), ("blood_highlight", 50000, 300), ("_blood-zsh-redraw", 10000, 80))
    for before, buffers in ("", (b"", b"echo hi")), (USE_FAULTY_BLOOD, (b"trap",)):
        with Shell(before=before) as shell:
            shell.run("ZSH_AUTOSUGGEST_HISTORY_IGNORE='*nothing'")
            for buffer in buffers:
                shell.load_buffer(buffer)
                shell.widget("region_highlight+=('0 2 bold memo=other')")
                for command, times, limit in checks:
                    grown = growth_kib(shell, command, times)
                    assert grown < limit, f"{times} times {command} on {buffer!r} grew zsh by {grown} KiB"


def attempt(name):
    # Ends this worker if the test hangs, even in the kernel: opening a terminal has done that on macOS 27.2.
    signal.alarm(TEST_LIMIT)
    started = time.monotonic()
    try:
        globals()[name]()
        error = None
    except Exception:
        error = traceback.format_exc()
    signal.alarm(0)
    return name, time.monotonic() - started, error


def main():
    names = sys.argv[1:] or [name for name in globals() if name.startswith("test_")]
    failed = 0
    with concurrent.futures.ProcessPoolExecutor(min(len(names), os.cpu_count() or 1)) as pool:
        results = [pool.submit(attempt, name) for name in names]
        for name, result in zip(names, results):
            try:
                _, seconds, error = result.result()
            except concurrent.futures.process.BrokenProcessPool:
                # The pool cannot tell which test it was, and gives up on all that had not finished.
                print(f"FAIL: {name} (unfinished when a test crashed or ran for over {TEST_LIMIT}s)")
                failed += 1
                continue
            print(f"{'FAIL' if error else 'ok'}: {name} ({seconds:.1f}s)")
            if error:
                failed += 1
                print(error)
    return failed != 0


if __name__ == "__main__":
    sys.exit(main())
