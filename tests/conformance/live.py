"""An interactive `zsh -f` on a pseudo-terminal, confined to its own temporary directory, with the
highlighter under test loaded by live.zsh. Used by cases.py and fuzz.py."""

import fcntl
import os
import pathlib
import pty
import select
import shutil
import shlex
import signal
import struct
import tempfile
import termios
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MEMOS = {"original": "zsh-syntax-highlighting", "blood": "blood-zsh"}  # one adapter in impl/ for each
ZSH = os.environ.get("ZSH_BIN", "/bin/zsh")
ZLE_STARTED = b"\x1b[?2004h"  # ZLE enables bracketed paste whenever it takes over the terminal
STYLES = [line for line in (HERE / "live.zsh").read_text().split("CF_STYLE_NAMES=(\n", 1)[1]
          .split("\n)", 1)[0].split()]
STYLE_OF = {"fg=#0100%02x" % (16 + index): name for index, name in enumerate(STYLES)}


# Nothing but the shell itself may be executed.
NO_EXEC = """
(deny process-exec*)
(allow process-exec* (literal "%s") (literal "/usr/bin/sandbox-exec"))
""" % ZSH


class Died(Exception):
    """The shell ended, by itself or by a signal."""


class Hung(Exception):
    """The shell did not answer in time."""


class LiveShell:
    """A shell with `impl`, one of MEMOS. It can write only below `tmp`, a real path."""

    def __init__(self, impl, plugins, tmp, env=None, may_exec=True, timeout=10):
        self.timeout = timeout
        self.output = b""
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="cf.", dir=tmp))
        (self.home / "cwd").mkdir()
        environment = {
            "HOME": str(self.home), "ZDOTDIR": str(self.home), "TMPDIR": str(self.home),
            "TMPPREFIX": str(self.home / "zsh"), "TERM": "xterm-256color", "LC_ALL": "en_US.UTF-8",
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "CF_HOME": str(self.home), "CF_IMPL": str(HERE / "impl" / f"{impl}.zsh"),
            "CF_BLOOD": str(ROOT), "CF_PLUGINS": str(plugins), **(env or {}),
        }
        arguments = ["sandbox-exec", "-D", f"TMP={tmp}", "-D", "REALHOME=/Users", "-D", f"CHECKOUT={ROOT}",
                     "-p", (HERE / "confine.sb").read_text() + ("" if may_exec else NO_EXEC), ZSH, "-f", "-i"]
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(self.home)
            os.execve("/usr/bin/sandbox-exec", arguments, environment)
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
            self.wait(lambda: ZLE_STARTED in self.output, "the first prompt")
            self.command(f"source {shlex.quote(str(HERE / 'live.zsh'))}")
        except BaseException:
            self.close()
            raise

    def close(self):
        os.close(self.fd)
        if self.pid:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
            self.pid = None
        shutil.rmtree(self.home, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def pump(self, seconds=0.01):
        if select.select([self.fd], [], [], seconds)[0]:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                data = b""
            if not data:
                pid, status = os.waitpid(self.pid, 0)
                self.pid = None
                raise Died(f"status {status}; last output {self.output[-300:]!r}")
            self.output += data

    def wait(self, ready, what, timeout=None):
        deadline = time.monotonic() + (timeout or self.timeout)
        while not ready():
            if time.monotonic() > deadline:
                raise Hung(f"no {what}; last output {self.output[-300:]!r}")
            self.pump()

    def send(self, keys):
        while keys:
            keys = keys[os.write(self.fd, keys[:512]):]
            self.pump(0)

    def enter(self, line):
        """Types a line and Enter, and waits until ZLE reads the next one."""
        starts = self.output.count(ZLE_STARTED)
        self.send(line.encode() + b"\r")
        self.wait(lambda: self.output.count(ZLE_STARTED) > starts, f"prompt after {line!r}")

    def finished(self, keys, timeout=None):
        """Sends `keys` and waits until live.zsh reports that it is done."""
        flag = self.home / "finished"
        flag.unlink(missing_ok=True)
        self.send(keys)
        self.wait(lambda: flag.exists() and flag.read_bytes() == b"done", f"answer to {keys!r}", timeout)

    def command(self, line):
        starts = self.output.count(ZLE_STARTED)
        self.finished(line.encode() + b"\r")
        self.wait(lambda: self.output.count(ZLE_STARTED) > starts, "prompt")

    def read(self, name):
        try:
            return (self.home / name).read_bytes().decode("utf-8", "surrogateescape")
        except FileNotFoundError:
            return ""


def records(text, separator="\0"):
    """Splits NUL-terminated records."""
    return text.split(separator)[:-1]


def region(entry):
    """One live region_highlight entry as (start, end, style name), counted from 0, end exclusive."""
    start, end, spec, *rest = entry.split(" ")
    return int(start), int(end), STYLE_OF.get(spec.lower(), spec)


def regions(record, impl):
    """The regions of one dump that belong to `impl` and show something."""
    entries = record.split("\1") if record else []
    found = [region(entry) for entry in entries if entry.endswith(f" memo={MEMOS[impl]}")]
    return [one for one in found if one[2] != "none"]
