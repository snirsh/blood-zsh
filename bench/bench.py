#!/usr/bin/env python3
"""Times every key of a fixed corpus in a real `zsh -f -i`, for this module and the original plugins.

A key's time runs from just before it is written to the pseudo-terminal until zsh waits for the next
one, with everything computed and drawn. Both ends are readings of the same clock: bench.py's
time.time_ns() and zsh's $EPOCHREALTIME. No code runs inside zsh in between, so the plugins see the
same shell as without a benchmark. The next key follows once the shell is idle and an asynchronous
suggestion has arrived; keys therefore never queue, and the shell stays on a fast core at full clock.

Every shell gets a temporary HOME and ZDOTDIR. Run through scripts/bench.sh.
"""

import argparse
import collections
import ctypes
import fcntl
import gc
import hashlib
import json
import os
import pathlib
import platform
import pty
import random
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

ROOT = pathlib.Path(__file__).resolve().parents[1]
ZSH = os.environ.get("ZSH_BIN", "/bin/zsh")
TIMEOUT = 20
ZLE_STARTED = b"\x1b[?2004h"
ROUNDS = {10_000: 3, 1_000: 1, 100_000: 2}  # history size: rounds. One after another: side by side they would disturb each other
NAMES = {
    "zsh": "zsh without plugins",
    "zsh-autosuggestions": "zsh-autosuggestions",
    "zsh-autosuggestions-sync": "zsh-autosuggestions, synchronous",
    "zsh-syntax-highlighting": "zsh-syntax-highlighting",
    "both": "both original plugins",
    "blood-zsh": "blood-zsh",
}
KINDS = {"along": "follows it", "found": "new one", "miss": "none any more", "none": "still none"}
# What the corpus names. The commands are empty files that nothing runs.
COMMANDS = "cargo docker kubectl npm npx".split()
FILES = ("README.md package.json data.csv notes.txt manage.py Makefile .env src/app.js src/util.js "
         "src/components/Button.js src/components/Form.js docs/guide.md docs/api.md").split()


def read_corpus():
    lines = (ROOT / "bench/fixtures/corpus.txt").read_text().splitlines()
    return [tuple(line.split("\t", 1)) for line in lines]


def make_history(size, corpus):
    """Synthetic entries, oldest first. The `recent` lines of the corpus are 5 to 95 entries back, the
    `old` ones spread over the older nine tenths, and the `new` ones absent.

    It uses only random(), whose sequence for a seed never changes between Python versions.
    """
    rng = random.Random(20)
    number = lambda n: int(rng.random() * n)
    pick = lambda items: items[number(len(items))]
    words = ("api auth billing cache cart chart client config core demo deploy docs email events export "
             "forms gateway graph health images index invoice jobs layout ledger login mail media menu "
             "metrics orders panel parser payments profile proxy queue report router search server session "
             "shared shop store styles sync tasks theme tokens ui upload user web worker").split()
    word = lambda: pick(words)
    name = lambda: f"{word()}.{pick(['js', 'ts', 'css', 'md', 'py', 'go', 'json', 'yml'])}"
    kinds = [
        (14, lambda: f"git {pick(['add', 'checkout', 'restore', 'log --', 'blame'])} src/{word()}/{name()}"),
        (9, lambda: f"git checkout -b feature/{word()}-{word()}-{number(900)}"),
        (9, lambda: f'git commit -m "{pick(["Add", "Fix", "Move", "Remove", "Rename", "Test"])} '
                    f'{word()} {word()} {number(9000)}"'),
        (4, lambda: f"git push origin feature/{word()}-{word()}"),
        (12, lambda: f"cd ~/projects/{word()}/{word()}"),
        (10, lambda: f"ls {pick(['-l', '-la', '-lh', '-lt'])} {word()}/{word()}"),
        (7, lambda: f"cat {word()}/{name()}"),
        (7, lambda: f"vim src/{word()}/{name()}"),
        (6, lambda: f'grep -rn "{word()}_{word()}" {pick(["src", "docs", "lib"])}/{word()}'),
        (5, lambda: f"npm {pick(['run', 'install', 'uninstall'])} {word()}-{word()}"),
        (4, lambda: f"docker {pick(['stop', 'restart', 'inspect', 'rm -f'])} {word()}-{number(50)}"),
        (3, lambda: f"kubectl {pick(['describe', 'delete'])} pod {word()}-{number(1 << 24):06x}"),
        (3, lambda: f"curl -s http://localhost:{3000 + number(6000)}/{word()}/{number(5000)}"),
        (3, lambda: f"python3 scripts/{word()}_{word()}.py --limit {number(1000)}"),
        (2, lambda: f"mkdir -p {word()}/{word()}/{word()}"),
        (2, lambda: f"ssh {word()}-{number(40)}.internal"),
    ]
    bag = [make for weight, make in kinds for _ in range(weight)]
    entries = [pick(bag)() for _ in range(size)]
    recent, old = ([text for tag, text in corpus if tag == wanted] for wanted in ("recent", "old"))
    for i, text in enumerate(recent):
        entries[size - 6 - 10 * i] = text
    for i, text in enumerate(old):
        entries[int(size * 0.9 * (i + 0.5) / len(old))] = text
    return entries


def expected(entries, corpus):
    """For each key of each line: which kind it is, and the suggestion on display after it."""
    newest = {}
    for entry in reversed(entries):
        for end in range(1, len(entry) + 1):
            newest.setdefault(entry[:end], entry)
    lines = []
    for _, text in corpus:
        shown, keys = None, []
        for end in range(1, len(text) + 1):
            if shown and len(shown) >= end and shown.startswith(text[:end]):
                kind = "along"
            else:
                kind = "none" if keys and not shown else "miss"
                shown = newest.get(text[:end])
                kind = "found" if shown else kind
            keys.append((kind, (shown or "")[end:]))
        lines.append(keys)
    return lines


libproc = ctypes.CDLL("/usr/lib/libproc.dylib")


def instructions(pid):
    """What the process has executed on all cores, and on the fast ones (rusage_info_v6)."""
    info = (ctypes.c_uint64 * 64)()
    if libproc.proc_pid_rusage(pid, 6, info):
        return 0, 0
    return info[31], info[40]


class Shell:
    def __init__(self, plugin, history):
        self.home = home = pathlib.Path(tempfile.mkdtemp(prefix="blood-zsh-bench."))
        (home / "bin").mkdir()
        for name in COMMANDS:
            (home / "bin" / name).touch(0o755)
        for name in FILES:
            for tree in ("project", "projects/demo"):
                (home / tree / name).parent.mkdir(parents=True, exist_ok=True)
                (home / tree / name).touch()
        (home / "history").symlink_to(history)
        (home / "plugin.zsh").write_text(plugin)
        (home / "shell.zsh").symlink_to(ROOT / "bench/shell.zsh")
        for name in ("probe", "reply"):
            os.mkfifo(home / name)
        self.probe, self.reply = (os.open(home / name, os.O_RDWR) for name in ("probe", "reply"))
        self.output = self.replies = b""
        self.outputs = []
        self.pid, self.terminal = pty.fork()
        if self.pid == 0:
            os.chdir(home)
            os.execve(ZSH, ["zsh", "-f", "-i"], {
                "HOME": str(home), "ZDOTDIR": str(home), "TERM": "xterm-256color", "LC_ALL": "en_US.UTF-8",
                "PATH": f"{home}/bin:/usr/bin:/bin",
            })
        self.poll = select.poll()
        self.poll.register(self.terminal, select.POLLIN)
        self.poll.register(self.reply, select.POLLIN)
        try:
            fcntl.ioctl(self.terminal, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
            self.wait(lambda: ZLE_STARTED in self.output)
            os.write(self.terminal, b"source $ZDOTDIR/shell.zsh\n")
            if self.message() != ["ready"]:
                raise AssertionError("the shell did not start")
            self.idle()
        except BaseException:
            self.__exit__()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.kill(self.pid, signal.SIGKILL)
        for fd in (self.terminal, self.probe, self.reply):
            os.close(fd)
        os.waitpid(self.pid, 0)
        shutil.rmtree(self.home)

    def pump(self, timeout):
        """Reads what has arrived, in ms at most `timeout`, and says whether there was anything."""
        events = self.poll.poll(timeout)
        now = time.time_ns()
        for fd, _ in events:
            data = os.read(fd, 65536)
            if fd == self.reply:
                self.replies += data
            else:
                self.output += data
                self.outputs.append(now)
        return bool(events)

    def wait(self, ready):
        deadline = time.monotonic() + TIMEOUT
        while not ready():
            if time.monotonic() > deadline:
                raise AssertionError(f"timed out; last output {self.output[-600:]!r}")
            self.pump(1000)

    def message(self):
        self.wait(lambda: b"\n" in self.replies)
        line, self.replies = self.replies.split(b"\n", 1)
        return line.decode().split(" ")

    def idle(self):
        """Returns when the shell became idle and when an asynchronous suggestion was drawn, in ns."""
        os.write(self.probe, b".")
        kind, now, pending = self.message()
        if kind != "idle":
            raise AssertionError(f"unexpected {kind}")
        return float(now) * 1e9, float(self.message()[1]) * 1e9 if pending else None

    def press(self, key):
        """Presses a key and returns what it took, with times in µs."""
        self.outputs = []
        before = instructions(self.pid)
        start = time.time_ns()
        os.write(self.terminal, key)
        idle, drawn = self.idle()
        while self.pump(0):
            pass
        after = instructions(self.pid)
        return {
            "idle": (idle - start) / 1e3,  # the shell waits for the next key
            "echo": (self.outputs[0] - start) / 1e3,  # bench.py received the first output for this key
            "frame": (self.outputs[-1] - start) / 1e3,  # and the last
            "suggestion": drawn and (drawn - start) / 1e3,
            "instructions": after[0] - before[0],
            "fast": after[1] - before[1],
        }

    def new_prompt(self):
        return self.press(b"\x18\x0e")

    def state(self):
        os.write(self.terminal, b"\x18\x04")
        self.wait(lambda: b"\n" in self.replies)
        line, self.replies = self.replies.split(b"\n", 1)
        self.idle()
        return line.decode()


def measure(config, plugin, history, corpus, want):
    """Types the whole corpus in a new shell. Every line gets a new prompt, which clears the caches of
    zsh-syntax-highlighting as in real use, and is checked halfway."""
    rows = []
    with Shell(plugin, history) as shell:
        for text in ("git show x", "ls -la 'a b' | cat"):  # the first line of a shell is slower
            for char in text:
                shell.press(char.encode())
            shell.new_prompt()
        for line, (_, text) in enumerate(corpus):
            for i, char in enumerate(text):
                rows.append({"line": line, "key": i, "kind": want[line][i][0], **shell.press(char.encode())})
                if i == len(text) // 2:
                    check(shell.state(), config, text[:i + 1], want[line][i][1])
            rows.append({"line": line, "key": None, "kind": "prompt", **shell.new_prompt()})
    return rows


def check(state, config, typed, suggestion):
    """Fails if the shell under test does not do its job: its times would mean nothing."""
    quote = lambda text: "$'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if config in ("zsh", "zsh-syntax-highlighting"):
        suggestion = ""
    _, regions, shown = state.split(" ", 2)
    if shown != f"{quote(typed)} {quote(suggestion)}":
        raise AssertionError(f"{config}: expected {typed!r} and {suggestion!r}, but zsh shows {shown}")
    if (config in ("zsh-syntax-highlighting", "both", "blood-zsh")) and int(regions) - bool(suggestion) < 1:
        raise AssertionError(f"{config}: nothing is highlighted in {typed!r}")


def quantile(values, q):
    """Interpolates linearly between the two closest ranks."""
    values = sorted(values)
    at = (len(values) - 1) * q
    low = int(at)
    return values[low] + (values[min(low + 1, len(values) - 1)] - values[low]) * (at - low)


def summary(rounds, field):
    """p50, p95 and p99 over all keys, each with the lowest and highest value of a single round."""
    values = [[row[field] for row in rows if row[field] is not None] for rows in rounds]
    values = [v for v in values if v]
    if not values:
        return None
    every = [v for vs in values for v in vs]
    result = {"n": len(every)}
    for q in (50, 95, 99):
        per_round = [quantile(v, q / 100) for v in values]
        result[f"p{q}"] = round(quantile(every, q / 100), 1)
        result[f"p{q}_rounds"] = [round(min(per_round), 1), round(max(per_round), 1)]
    return result


def summarise(rounds):
    keys = [[row for row in rows if row["key"] is not None] for rows in rounds]
    every = [row for rows in keys for row in rows]
    total = sum(row["instructions"] for row in every)
    result = {field: summary(keys, field) for field in ("idle", "echo", "frame", "suggestion", "instructions")}
    result["prompt"] = summary([[row for row in rows if row["key"] is None] for rows in rounds], "idle")
    result["kinds"] = {kind: summary([[row for row in rows if row["kind"] == kind] for rows in keys], "idle")
                       for kind in KINDS}
    # Until the suggestion is on the screen, whether zsh was ready before that or not.
    result["shown"] = summary([[{"shown": row["suggestion"] or row["idle"]} for row in rows if row["kind"] == "found"]
                               for rows in keys], "shown")
    result["fast_core_share"] = round(sum(row["fast"] for row in every) / total, 4) if total else None
    return result


def table(header, rows):
    widths = [max(len(str(cell)) for cell in column) for column in zip(header, *rows)]
    for row in (header, *rows):
        first, *rest = (str(cell) for cell in row)
        print("  " + first.ljust(widths[0]), *(cell.rjust(width) for cell, width in zip(rest, widths[1:])), sep="  ")
    print()


def report(cells, corpus):
    number = lambda value: "-" if value is None else f"{value:,.0f}"
    get = lambda cell, q: None if cell is None else cell[q]
    main = {config: cell for (config, size), cell in cells.items() if size == 10_000}
    keys = sum(len(text) for _, text in corpus)
    print(f"\nFrom a key until zsh is ready for the next one, in µs ({keys:,} keys, 10,000 history entries):\n")
    table(["", "p50", "p95", "p99", "suggestion p50", "p95", "new prompt", "Minstr/key"], [
        [NAMES[config], *(number(cell["idle"][q]) for q in ("p50", "p95", "p99")),
         number(get(cell["suggestion"], "p50")), number(get(cell["suggestion"], "p95")),
         number(cell["prompt"]["p50"]), f"{cell['instructions']['p50'] / 1e6:.2f}"] for config, cell in main.items()])
    print("  `suggestion`: until it is on the screen, where that is later. `new prompt`: from an empty line to the next.\n")
    print("p50 by what happens to the suggestion, in µs:\n")
    table(["", *KINDS.values()], [
        [NAMES[config], *(number(get(cell["kinds"][kind], "p50")) for kind in KINDS)] for config, cell in main.items()])
    sizes = sorted({size for _, size in cells})
    configs = [config for config in main if all((config, size) in cells for size in sizes)]
    if len(sizes) > 1:
        print("p50 / p95 by history size, in µs:\n")
        table(["", *(f"{size:,}" for size in sizes)], [
            [NAMES[config], *(f"{number(cells[config, size]['idle']['p50'])} / {number(cells[config, size]['idle']['p95'])}"
                              for size in sizes)] for config in configs])
    slow = [f"{NAMES[config]} ({size:,})" for (config, size), cell in cells.items()
            if (cell["fast_core_share"] or 1) < 0.95]
    if slow:
        print(f"WARNING: macOS ran part of this on efficiency cores, so it is too slow: {', '.join(slow)}. Close other work and repeat.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plugins", type=pathlib.Path, required=True, help="directory of the original plugins")
    parser.add_argument("--quick", action="store_true", help="one round with 10,000 entries only")
    parser.add_argument("--out", type=pathlib.Path, default=ROOT / "bench/out", help="directory for the results")
    options = parser.parse_args()

    source = lambda path: f"source {shlex.quote(str(path))}\n"
    suggestions = source(options.plugins / "zsh-autosuggestions/zsh-autosuggestions.zsh")
    highlighting = source(options.plugins / "zsh-syntax-highlighting/zsh-syntax-highlighting.zsh")
    plugins = {
        "zsh": "",
        "zsh-autosuggestions": suggestions,
        "zsh-autosuggestions-sync": suggestions + "unset ZSH_AUTOSUGGEST_USE_ASYNC\n",
        "zsh-syntax-highlighting": highlighting,
        "both": suggestions + highlighting,  # its README asks for this order
        "blood-zsh": source(ROOT / "zsh/blood-zsh.zsh"),
    }
    sized = [config for config in plugins if config not in ("zsh", "zsh-syntax-highlighting")]
    rounds = {10_000: 1} if options.quick else ROUNDS
    corpus = read_corpus()
    options.out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    measured = collections.defaultdict(list)
    gc.disable()
    with tempfile.TemporaryDirectory(prefix="blood-zsh-bench.") as scratch:
        histories, want = {}, {}
        for size in rounds:
            entries = make_history(size, corpus)
            histories[size] = pathlib.Path(scratch) / f"history.{size}"
            histories[size].write_text("\n".join(entries) + "\n")
            want[size] = expected(entries, corpus)
        # Each round visits the configurations in another order, so that a busy moment does not always
        # hit the same one.
        for number in range(max(rounds.values())):
            cells = [(config, size) for size in rounds if number < rounds[size]
                     for config in (plugins if size == 10_000 else sized)]
            turn = number * 5 % len(cells)
            for config, size in cells[turn:] + cells[:turn]:
                print(f"\r\033[Kround {number + 1}: {NAMES[config]}, {size:,} entries", end="", file=sys.stderr, flush=True)
                measured[config, size].append(measure(config, plugins[config], histories[size], corpus, want[size]))
        hashes = {str(size): hashlib.sha256(path.read_bytes()).hexdigest() for size, path in histories.items()}
    print("\r\033[K", end="", file=sys.stderr)
    order = [(config, size) for size in rounds for config in plugins if (config, size) in measured]
    results = {cell: summarise(measured[cell]) for cell in order}
    report(results, corpus)
    run = lambda *command: subprocess.run(command, capture_output=True, text=True).stdout.strip()
    data = {
        "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "machine": run("sysctl", "-n", "machdep.cpu.brand_string"),
        "macos": platform.mac_ver()[0],
        "zsh": run(ZSH, "-f", "-c", "print -r -- $ZSH_VERSION"),
        "seconds": round(time.monotonic() - started, 1),
        "load": os.getloadavg(),
        "unit": "microseconds",
        "corpus_sha256": hashlib.sha256((ROOT / "bench/fixtures/corpus.txt").read_bytes()).hexdigest(),
        "history_sha256": hashes,
        "results": [{"config": config, "name": NAMES[config], "history": size, "rounds": rounds[size], **cell}
                    for (config, size), cell in results.items()],
    }
    (options.out / "results.json").write_text(json.dumps(data, indent=1) + "\n")
    with open(options.out / "keys.csv", "w") as out:
        out.write("config,history,round,line,key,kind,idle_us,echo_us,frame_us,suggestion_us,instructions\n")
        for config, size in order:
            for number, rows in enumerate(measured[config, size]):
                for row in rows:
                    late = "" if row["suggestion"] is None else f"{row['suggestion']:.1f}"
                    key = "" if row["key"] is None else row["key"]
                    out.write(f"{config},{size},{number},{row['line']},{key},{row['kind']},{row['idle']:.1f},"
                              f"{row['echo']:.1f},{row['frame']:.1f},{late},{row['instructions']}\n")
    print(f"{data['machine']}, macOS {data['macos']}, {data['zsh']}, {data['seconds']} s. "
          f"Wrote results.json and keys.csv to {options.out}.")


if __name__ == "__main__":
    main()
