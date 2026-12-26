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
  { print -l -- ${(ok)functions} ${(ok)builtins} $module_path ${(ok)aliases}
    typeset +; setopt; bindkey -L; zle -lL; zstyle -L } > $ZDOTDIR/$1
}
"""


SOURCE = "source $ZDOTDIR/glue.zsh"
OTHER_PLUGIN = ("autoload -Uz add-zle-hook-widget; other-hook() {}; "
                "add-zle-hook-widget line-pre-redraw other-hook; add-zle-hook-widget line-finish other-hook")
USE_FAULTY_BLOOD = f"module_path+=({shlex.quote(str(ROOT / 'build/fault'))})"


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
    """An interactive zsh that has sourced SETUP and, unless `load` is false, the glue.

    `before` runs ahead of the glue. The glue is reached through a symlink, and finds build/ itself.
    """

    def __init__(self, before="", load=True, locale="en_US.UTF-8"):
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="blood-zsh-pty."))
        (self.home / "glue.zsh").symlink_to(ROOT / "zsh/blood-zsh.zsh")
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
        if before:
            self.run(before)
        if load:
            self.run(SOURCE)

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


def run_script(script):
    """Runs `script` in a non-interactive zsh and returns its stdout and stderr."""
    with tempfile.TemporaryDirectory(prefix="blood-zsh-pty.") as home:
        env = {"HOME": home, "ZDOTDIR": home, "PATH": "/usr/bin:/bin", "TERM": "xterm"}
        result = subprocess.run([ZSH, "-f", "-c", script], env=env, capture_output=True, timeout=TIMEOUT)
    return result.stdout, result.stderr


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


def test_runs_and_records_only_what_was_typed():
    with Shell() as shell:
        command = b"print -r -- hi"
        shell.send(command)
        shell.check_shown(command)
        shell.screen_after(b"\x0c", b"READY> " + command + marker(command))
        raw = plain(shell.screen_after(b"\n", b"\nhi\r\n"))
        # The final redraw blanks the marker out of the accepted line, and nothing brings it back.
        erased = rb"\x1b\[K| {%d}" % len(marker(command).strip())
        assert re.search(erased, raw.split(b"\nhi")[0]) and b"[blood" not in raw, raw
        shell.check_shown(b"")
        shell.run("fc -ln -2 > $ZDOTDIR/recent")
        source = f"{SOURCE}; print -n done > $ZDOTDIR/finished".encode()
        equal(shell.file("recent"), source + b"\n" + command + b"\n")


def test_reload_is_idempotent():
    # OTHER_PLUGIN's hooks must survive both loading and unloading.
    with Shell(before=OTHER_PLUGIN, load=False) as shell:
        shell.run("snapshot initial")
        shell.run(f"{SOURCE}; snapshot loaded")
        shell.run("blood-zsh-unload; snapshot unloaded")
        shell.run(f"repeat 25 {{ {SOURCE}; blood-zsh-unload; ( : ) }}; snapshot unloaded-again")
        shell.run(f"{SOURCE}; snapshot loaded-again")
        shell.run(f"{SOURCE}; snapshot sourced-twice")
        shell.run("repeat 25 { zmodload -u blood_zsh; ( : ); zmodload blood_zsh }; snapshot remodloaded")
        for name in ("loaded-again", "sourced-twice", "remodloaded"):
            equal(shell.file(name), shell.file("loaded"))
        equal(shell.file("unloaded-again"), shell.file("unloaded"))
        # Unloading leaves nothing but the module_path entry.
        initial = shell.file("initial").decode().splitlines()
        left = [line for line in shell.file("unloaded").decode().splitlines() if line not in initial]
        equal(left, [str(ROOT / "build")])

        # `disable` must not outlive the module that was loaded when it ran.
        shell.run("disable blood_suggest blood_highlight; zmodload -u blood_zsh; zmodload blood_zsh")
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        shell.send(b"\x15")
        shell.run("blood-zsh-unload")
        shell.send(b"echo hi")
        state = shell.state()
        equal((state["postdisplay"], state["highlights"]), (b"", b""))
        shell.exit()


def test_works_under_any_user_options():
    for option in ("ksh_arrays", "posix_builtins", "sh_word_split", "no_unset", "err_return",
                   "warn_create_global", "ksh_glob"):
        # A plugin that loaded add-zle-hook-widget first decides which options that function runs under.
        for before, after in ((f"setopt {option}", ":"), (":", f"setopt {option}"),
                              (OTHER_PLUGIN, f"setopt {option}")):
            with Shell(before=before) as shell:
                shell.run(after)
                shell.send(b"echo hi")
                shell.check_shown(b"echo hi")
                shell.send(b"\x15")
                shell.run(f"blood-zsh-unload; {SOURCE}; blood-zsh-unload; {SOURCE}")
                shell.send(b"echo hi")
                shell.check_shown(b"echo hi")
                assert not re.search(rb"No such|not found|Usage|bad |parameter not set", shell.output), shell.output


def test_loads_before_zle_does():
    # In a .zshrc the glue runs before zsh loads ZLE itself.
    script = f"{shlex.quote(str(ROOT / 'zsh/blood-zsh.zsh'))}; print $? $+widgets[_blood-zsh-redraw]"
    equal(run_script(f"zmodload -e zsh/zle && exit 9; source {script}"), (b"0 1\n", b""))


def test_a_failed_load_leaves_nothing():
    with Shell(load=False) as shell:
        (shell.home / "zsh").mkdir()
        shutil.copy(ROOT / "zsh/blood-zsh.zsh", shell.home / "zsh")  # no build/ next to it
        shell.run("source $ZDOTDIR/zsh/blood-zsh.zsh; print -r -- $? ${(M)${(k)functions}:#*blood*} > $ZDOTDIR/failed")
        equal(shell.file("failed"), b"1\n")


def test_disabled_builtins_stay_quiet():
    with Shell() as shell:
        for builtin, survivor in (("blood_highlight", "postdisplay"), ("blood_suggest", "highlights")):
            shell.run(f"disable {builtin}")
            shell.send(b"echo hi")
            state = shell.state()
            for name, want in (("postdisplay", marker(b"echo hi")), ("highlights", underline(b"echo hi"))):
                equal(state[name], want if name == survivor else b"")
            shell.send(b"\x15")
            shell.run(f"enable {builtin}")
        assert b"not found" not in shell.output, shell.output


def test_unload_inside_a_widget_clears_the_display():
    with Shell() as shell:
        shell.send(b"echo hi")
        # The second memo only starts like this module's own.
        others = b"0 2 bold memo=other\n1 3 bold memo=blood-zsh-theme"
        shell.widget("region_highlight+=(%s)" % " ".join(f"'{line}'" for line in others.decode().split("\n")))
        # Redraws replace this module's region and keep the other plugins'.
        equal(shell.state()["highlights"], others + b"\n" + underline(b"echo hi"))
        shell.widget("zmodload -u blood_zsh")
        # The hook is still installed, so typing also shows that it stays quiet.
        shell.send(b"!")
        state = shell.state()
        equal(state["buffer"], b"echo hi!")
        equal((state["postdisplay"], state["highlights"]), (b"", others))
        assert b"not found" not in shell.output, shell.output
        shell.exit()


def test_keeps_text_that_another_widget_displays():
    with Shell() as shell:
        shell.send(b"echo hi")
        shell.check_shown(b"echo hi")
        shell.widget("POSTDISPLAY=theirs")
        shell.send(b"!")
        equal(shell.state()["postdisplay"], b"theirs")
        shell.widget("POSTDISPLAY=")
        shell.check_shown(b"echo hi!")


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


def test_statuses_and_untouched_namesakes():
    names = "BUFFER=mine POSTDISPLAY=mine region_highlight=(mine)"
    probe = "blood_suggest; a=$?; blood_highlight; print -rn -- $a $? $POSTDISPLAY $region_highlight > $ZDOTDIR/"
    with Shell() as shell:
        shell.run(probe + "unset")
        equal(shell.file("unset"), b"2 2")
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
        shell.widget(probe + "widget")
        equal(shell.file("widget"), b"0 0" + b" " + marker(b"echo hi") + b" " + underline(b"echo hi"))
        shell.check_shown(b"echo hi")


def test_blood_failures_clear_the_display():
    # The second hook must still run after a failure in this module's own.
    before = USE_FAULTY_BLOOD + "; others=0; other-hook() { (( others++ )); return 0 }"
    with Shell(before=before) as shell:
        shell.run("add-zle-hook-widget line-pre-redraw other-hook")
        for fault in (b"trap here", b"refuse here", b"long here", b"enter"):
            shell.run("unset BLOOD_FAULT")
            shell.send(b"fine")
            shell.widget("region_highlight+=('0 1 bold')")
            state = shell.state()
            equal((state["postdisplay"], state["highlights"]),
                  (b" fine", b"0 1 bold\n0 4 underline memo=blood-zsh"))
            if fault == b"enter":
                shell.widget("export BLOOD_FAULT=enter")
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


def test_survives_traps_during_calls():
    with Shell() as shell:
        shell.run("TRAPUSR1() { x=$(:) }")
        shell.send(b"echo hi")
        flag = shell.home / "finished"
        flag.unlink()
        (shell.home / "snippet").write_text(
            "typeset -F SECONDS=0; while (( SECONDS < 1.5 )); do blood_suggest; blood_highlight; done")
        shell.send(b"\x18e")
        deadline = time.monotonic() + TIMEOUT
        while not flag.exists() and time.monotonic() < deadline:
            os.kill(shell.pid, signal.SIGUSR1)
            equal(os.waitpid(shell.pid, os.WNOHANG), (0, 0))
            time.sleep(0.0003)
        shell.check_shown(b"echo hi")
        shell.exit()


def test_does_not_leak():
    def growth_kib(shell, builtin):
        def resident():
            return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(shell.pid)]))
        shell.widget(f"repeat 2000 {builtin}")
        before = resident()
        shell.widget(f"repeat 50000 {builtin}")
        return resident() - before

    # Losing one 16-byte block per call would cost about 780 KiB.
    for before, buffers in ("", (b"", b"echo hi")), (USE_FAULTY_BLOOD, (b"trap",)):
        with Shell(before=before) as shell:
            for buffer in buffers:
                shell.load_buffer(buffer)
                shell.widget("region_highlight+=('0 2 bold memo=other')")
                for builtin in ("blood_suggest", "blood_highlight"):
                    grown = growth_kib(shell, builtin)
                    assert grown < 300, f"50000 {builtin} calls on {buffer!r} grew zsh by {grown} KiB"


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
