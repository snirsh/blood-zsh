#!/usr/bin/env python3
"""Drives a real `zsh -f -i` through a PTY, one keystroke at a time, with blood-zsh loaded.

Every shell gets a temporary HOME and ZDOTDIR with synthetic history, so no test can reach the
user's own files. Run through scripts/test.sh, which builds the modules first. Pass test names to
run only those.
"""

import concurrent.futures
import fcntl
import os
import pathlib
import pty
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[2]
ZSH = os.environ.get("ZSH_BIN", "/bin/zsh")
TIMEOUT = 10
ZLE_STARTED = b"\x1b[?2004h"  # ZLE enables bracketed paste whenever it takes over the terminal
HISTORY = "echo synthetic one\nls /synthetic\n"

SETUP = r"""
PS1='READY> '
HISTFILE=$ZDOTDIR/history HISTSIZE=100 SAVEHIST=100
fc -R
bindkey -e
zmodload zsh/parameter zsh/zleparameter zsh/mapfile

# ^X d: record the live ZLE state.
test-dump() {
  print -rn -- "$BUFFER" > $ZDOTDIR/buffer
  print -rn -- "$POSTDISPLAY" > $ZDOTDIR/postdisplay
  print -rn -- "${(F)region_highlight}" > $ZDOTDIR/highlights
  print -rn -- "${(kv)history}" > $ZDOTDIR/past
  print -n done > $ZDOTDIR/finished
}
# ^X b: load the buffer from a file, for bytes that are awkward to type.
test-load() { BUFFER=$mapfile[$ZDOTDIR/input] CURSOR=0 }
# ^X e: run a snippet inside a widget.
test-eval() { source $ZDOTDIR/snippet; print -n done > $ZDOTDIR/finished }
zle -N test-dump; bindkey '^Xd' test-dump
zle -N test-load; bindkey '^Xb' test-load
zle -N test-eval; bindkey '^Xe' test-eval

# Everything a load could leave behind, in a stable order.
snapshot() {
  { print -l -- ${(ok)functions} ${(ok)builtins} $module_path; zle -lL; zstyle -L } > $ZDOTDIR/$1
}
"""


def marker(buffer):
    """The M2 suggestion for `buffer`, computed independently of blood/core/suggest.blood."""
    if not buffer:
        return b""
    digest = 0x811C9DC5
    for byte in buffer:
        digest = (digest ^ byte) * 0x01000193 & 0xFFFFFFFF
    return b" [blood %d:%08x]" % (len(buffer), digest)


def underline(buffer):
    """The M2 region for `buffer`. `surrogateescape` maps a malformed byte to one character, like ZLE."""
    text = buffer.decode("utf-8", "surrogateescape")
    word = re.search(r"[^ \t\n]+", text)
    return b"%d %d underline memo=blood-zsh" % word.span() if word else b""


class Shell:
    def __init__(self, module_dir=ROOT / "build", load=True, locale="en_US.UTF-8"):
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="blood-zsh-pty."))
        (self.home / "history").write_text(HISTORY)
        (self.home / "setup.zsh").write_text(SETUP)
        self.output = b""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(self.home)
            home = str(self.home)
            os.execve(ZSH, ["zsh", "-f", "-i"], {
                "HOME": home, "ZDOTDIR": home, "TERM": "xterm",
                "LC_ALL": locale, "PATH": "/usr/bin:/bin",
            })
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
        self.wait_for_zle(0)
        self.run("source $ZDOTDIR/setup.zsh")
        self.run(f"module_path+=({module_dir})")
        if load:
            self.run(f"source {ROOT}/zsh/blood-zsh.zsh")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.fd)  # hangs up a shell that is still running
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass  # exit() already reaped it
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
        self.finished(b"\x18d")
        return {name: self.file(name) for name in ("buffer", "postdisplay", "highlights", "past")}

    def check_shown(self, buffer):
        """The live buffer is `buffer`, and the module's display state was derived from it."""
        state = self.state()
        equal(state["buffer"], buffer)
        equal(state["postdisplay"], marker(buffer))
        equal(state["highlights"], underline(buffer))

    def screen_after(self, keys, text):
        """Sends `keys`, waits for `text` ignoring colours, and returns the raw output."""
        start = len(self.output)
        self.send(keys)
        self.wait(lambda: text in plain(self.output[start:]), text)
        return self.output[start:]

    def exit(self):
        self.send(b"\x15exit\n")
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                return equal(status, 0)
            self.pump()
        raise AssertionError("zsh did not exit")


def plain(output):
    return re.sub(rb"\x1b\[[0-9;]*m", b"", output)


def equal(got, want):
    if got != want:
        raise AssertionError(f"got {got[:300] if isinstance(got, bytes) else got!r}, "
                             f"want {want[:300] if isinstance(want, bytes) else want!r}")


def test_reads_and_writes_the_live_buffer():
    with Shell() as shell:
        shell.check_shown(b"")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        shell.send(b" there")
        shell.check_shown(b"echo hi there")
        shell.send(b"\x7f" * 6)
        shell.check_shown(b"echo hi")
        # What the user sees: ^L redraws the line, with the marker after it and `echo` underlined.
        raw = shell.screen_after(b"\x0c", b"READY> echo hi" + marker(b"echo hi"))
        assert re.search(rb"\x1b\[4mecho\x1b\[(24|0)?m", raw), raw


def test_runs_only_what_was_typed():
    with Shell() as shell:
        shell.send(b"print -r -- hi")
        shell.check_shown(b"print -r -- hi")
        suggestion = marker(b"print -r -- hi")
        shell.screen_after(b"\x0c", b"READY> print -r -- hi" + suggestion)
        raw = plain(shell.screen_after(b"\n", b"\nhi\r\n"))
        # The final redraw blanks the marker out of the accepted line, and nothing brings it back.
        erased = rb"\x1b\[K| {%d}" % len(suggestion.strip())
        assert re.search(erased, raw.split(b"\nhi")[0]) and b"[blood" not in raw, raw
        shell.check_shown(b"")


def test_reload_is_idempotent():
    source = f"source {ROOT}/zsh/blood-zsh.zsh"
    with Shell(load=False) as shell:
        shell.run(f"{source}; snapshot loaded")
        shell.run("blood-zsh-unload; snapshot unloaded")
        shell.run(f"repeat 25 {{ {source}; blood-zsh-unload; ( : ) }}; snapshot unloaded-again")
        shell.run(f"{source}; snapshot loaded-again")
        shell.run(f"{source}; snapshot sourced-twice")
        shell.run("repeat 25 { zmodload -u blood_zsh; ( : ); zmodload blood_zsh }; snapshot remodloaded")
        for name in ("loaded-again", "sourced-twice", "remodloaded"):
            equal(shell.file(name), shell.file("loaded"))
        equal(shell.file("unloaded-again"), shell.file("unloaded"))
        leftovers = [line for line in shell.file("unloaded").decode().splitlines()
                     if "blood" in line and line != str(ROOT / "build")]
        equal(leftovers, [])

        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        shell.send(b"\x15")
        shell.run("blood-zsh-unload")
        shell.send(b"echo hi")
        state = shell.state()
        equal((state["postdisplay"], state["highlights"]), (b"", b""))
        shell.exit()


def test_unload_inside_a_widget_clears_the_display():
    with Shell() as shell:
        shell.send(b"echo hi")
        shell.widget("region_highlight+=('0 2 bold memo=other')")
        # Redraws replace this module's region and keep the other plugin's.
        equal(shell.state()["highlights"], b"0 2 bold memo=other\n" + underline(b"echo hi"))
        shell.widget("zmodload -u blood_zsh")
        # The hook is still installed, so typing also shows that it stays quiet.
        shell.send(b"!")
        state = shell.state()
        equal(state["buffer"], b"echo hi!")
        equal((state["postdisplay"], state["highlights"]), (b"", b"0 2 bold memo=other"))
        assert b"not found" not in shell.output, shell.output
        shell.exit()


def test_edge_inputs():
    with Shell() as shell:
        for buffer in (
            b"", b" ", b"\x00", b"a\x00b c", b"\x1b[31m\x07", b"echo 'a\nb'\n",
            "h\u00e9\U0001fa78 e\u0301".encode(), "\u0083\u00a0".encode(), b"x" * (1 << 20),
        ):
            shell.load_buffer(buffer)
            shell.check_shown(buffer)
        shell.send(b"\x15echo \x16\x00")  # ^V^@ types a NUL
        shell.check_shown(b"echo \x00")
        # In a UTF-8 locale zsh drops or replaces malformed input, so ask it what it kept.
        for keys in (b"ab\xffcd", b"\xe2\x82 x"):
            shell.load_buffer(keys)
            shell.check_shown(shell.state()["buffer"])
            shell.send(b"\x15" + keys)
            shell.check_shown(shell.state()["buffer"])
        shell.exit()


def test_non_utf8_buffers():
    # Only a single-byte locale lets raw bytes into BUFFER unchanged.
    with Shell(locale="C") as shell:
        for buffer in (b"\xff", b"\xc3", b"\xe2\x82 x", b"ec\xffho \xfe\x80", b"\x83\xa0\xa2",
                       bytes(range(256)), b"\x00\xff" * (1 << 15)):
            shell.load_buffer(buffer)
            shell.check_shown(buffer)
        shell.send(b"\x15ec\xffho")
        shell.check_shown(b"ec\xffho")
        shell.exit()


def test_never_executes_or_records_the_buffer():
    with Shell() as shell:
        before = shell.state()["past"]
        attack = b"$(touch pwned) `touch pwned` <(touch pwned) ${pwned::=1} $((pwned=1)); touch pwned"
        shell.send(attack)
        shell.check_shown(attack)
        equal(shell.state()["past"], before)
        shell.screen_after(b"\x03", b"READY> ")  # ^C abandons the line
        shell.run("print -rn -- ${+pwned} > $ZDOTDIR/is-set")
        equal(shell.file("is-set"), b"0")
        assert not (shell.home / "pwned").exists()
        equal(shell.file("history").decode(), HISTORY)


def test_does_nothing_without_writable_zle_state():
    with Shell() as shell:
        shell.run("blood_suggest; a=$?; blood_highlight; print -rn -- $a $? ${+POSTDISPLAY} "
                  "${+region_highlight} > $ZDOTDIR/plain")
        equal(shell.file("plain"), b"2 2 0 0")
        shell.run("BUFFER=mine POSTDISPLAY=mine; blood_suggest; print -rn -- $? $POSTDISPLAY > "
                  "$ZDOTDIR/namesake; unset BUFFER POSTDISPLAY")
        equal(shell.file("namesake"), b"2 mine")
        # Completion widgets see ZLE's parameters read-only.
        shell.run("in-completion() { blood_suggest; print -rn -- $? > $ZDOTDIR/completion }; "
                  "zle -C in-completion complete-word in-completion")
        shell.send(b"echo hi")
        shell.widget("zle in-completion")
        equal(shell.file("completion"), b"2")
        shell.check_shown(b"echo hi")


def test_blood_failures_clear_the_display():
    with Shell(module_dir=ROOT / "build/fault") as shell:
        for buffer in (b"trap here", b"refuse here"):
            shell.send(b"\x15" + buffer)
            shell.widget("POSTDISPLAY=stale; region_highlight=('0 1 bold' '0 2 underline memo=blood-zsh'); "
                         "blood_suggest; a=$?; blood_highlight; print -rn -- $a $? > $ZDOTDIR/statuses")
            equal(shell.file("statuses"), b"1 1")
            state = shell.state()
            equal((state["buffer"], state["postdisplay"], state["highlights"]), (buffer, b"", b"0 1 bold"))
        assert b"GARBAGE" not in shell.output
        shell.exit()


def test_refuses_another_zsh_version():
    script = f"module_path=({ROOT}/build); ZSH_VERSION=5.8; zmodload blood_zsh; print $? $+builtins[blood_suggest]"
    result = subprocess.run([ZSH, "-f", "-c", script], capture_output=True, timeout=TIMEOUT, check=True)
    equal(result.stdout, b"1 0\n")
    assert b"built for zsh" in result.stderr, result.stderr


def test_does_not_leak():
    calls = "repeat %d { blood_suggest; blood_highlight }"

    def resident_kib(shell):
        return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(shell.pid)]))

    with Shell() as shell:
        shell.send(b"echo hi")
        shell.widget(calls % 2000)
        before = resident_kib(shell)
        shell.widget(calls % 50000)
        grown = resident_kib(shell) - before
        # Losing one 16-byte block per call would already cost over 1500 KiB.
        assert grown < 1024, f"100000 calls grew zsh by {grown} KiB"
        shell.check_shown(b"echo hi")


def attempt(name):
    started = time.monotonic()
    try:
        globals()[name]()
        error = None
    except Exception:
        error = traceback.format_exc()
    return name, time.monotonic() - started, error


def main():
    names = sys.argv[1:] or [name for name in globals() if name.startswith("test_")]
    failed = 0
    with concurrent.futures.ProcessPoolExecutor(min(len(names), os.cpu_count() or 1)) as pool:
        for name, seconds, error in pool.map(attempt, names):
            print(f"{'FAIL' if error else 'ok'}: {name} ({seconds:.1f}s)")
            if error:
                failed += 1
                print(error)
    return failed != 0


if __name__ == "__main__":
    sys.exit(main())
