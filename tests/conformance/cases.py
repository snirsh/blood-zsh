#!/usr/bin/env -S python3 -I
"""Runs the original's own test cases (highlighters/main/test-data) in a live ZLE, with both highlighters.

Each case gets shells of its own on pseudo-terminals. ^X r sources the case inside a widget, runs the
zle-line-pre-redraw hook and records the live region_highlight. The original must do what its cases
expect, or this runner is wrong; a fourth word in an expectation marks a known failure of it. blood-zsh
must then give the same regions in the same order, known failures included. Files in adapted/ replace
cases that cannot run in a live ZLE. Run through scripts/conformance.sh.
"""

import argparse
import concurrent.futures
import pathlib
import re
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import live

def natural(entry):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", entry)]


def compare(buffer, expected, observed, expected_mismatch, unsorted):
    """The points of one case: (outcome, text), outcome being ok, fail, xfail, xpass or skip."""
    if unsorted:
        expected = sorted(expected, key=lambda words: natural(" ".join(words)))
        observed = sorted(observed, key=lambda one: natural("%d %d %s" % one))
    points, skip_mismatch = [], False
    for index, words in enumerate(expected):
        want = (int(words[0]), int(words[1]), words[2])
        todo = len(words) > 3
        skip_mismatch |= todo
        if index >= len(observed):
            points.append(("xfail" if skip_mismatch else "fail", f"missing {want}"))
            continue
        start, end, style = observed[index]
        got = (start + 1, end, style)
        text = f"[{got[0]},{got[1]}] {buffer[start:end]!r}"
        if got == want:
            points.append(("xpass" if todo else "ok", text))
        else:
            points.append(("xfail" if todo else "fail", f"{text}: want {want}, got {got}"))
    if skip_mismatch and not expected_mismatch:
        points.append(("skip", "cardinality"))
    else:
        same = len(expected) == len(observed)
        text = f"cardinality: want {len(expected)}, got {len(observed)}"
        points.append((("xpass" if same else "xfail") if expected_mismatch else ("ok" if same else "fail"), text))
    return points


def unquote(literal):
    """The value of the $'...' and '...' literals that the cases use for PREBUFFER."""
    if literal.startswith("$'"):
        return re.sub(r"\\(.)", lambda match: "\n" if match[1] == "n" else match[1], literal[2:-1])
    return literal[1:-1]


def run_case(path, impl, plugins, tmp):
    """What went wrong, the points of the case as the original's test counts them, and its regions."""
    source = path.read_text()
    prebuffer = re.search(r"^PREBUFFER=(.*)$", source, re.M)
    prebuffer = unquote(prebuffer[1]) if prebuffer else ""
    try:
        with live.LiveShell(impl, plugins, tmp) as shell:
            (shell.home / "case.zsh").write_text(source)
            (shell.home / "sets-cursor").write_text("yes" if re.search(r"^\s*CURSOR=", source, re.M) else "")
            for line in prebuffer.split("\n")[:-1]:
                shell.enter(line)
            shell.finished(b"\x18r")
            status, buffer, _, skip, fail, mismatch, unsorted = live.records(shell.read("case-info"))
            stderr, reached = shell.read("stderr"), shell.read("prebuffer-live")
            expected = [record.split("\1") for record in live.records(shell.read("expected"))]
            dump = live.records(shell.read("regions"))
    except (live.Died, live.Hung) as problem:
        return f"{type(problem).__name__}: {problem}", [], []
    if reached != prebuffer:
        return f"ZLE has PREBUFFER={reached!r}, not {prebuffer!r}", [], []
    if stderr or skip or fail or status != "0":
        return f"status {status}, {skip or fail}, stderr {stderr!r}", [], []
    observed = live.regions(dump[0], impl)
    return "", compare(buffer, expected, observed, mismatch, unsorted != "0"), observed


def check(path, plugins, tmp):
    """The case's problems, and whether it is a known failure of the original."""
    problem, points, want = run_case(path, "original", plugins, tmp)
    problems = [problem] if problem else []
    problems += [text for outcome, text in points if outcome in ("fail", "xpass")]
    problems = [f"the original: {text}" for text in problems]
    problem, _, got = run_case(path, "blood", plugins, tmp)
    if problem:
        problems.append(problem)
    elif got != want:
        extra, lacking = [one for one in got if one not in want], [one for one in want if one not in got]
        problems.append(f"only here {extra}, only in the original {lacking}" if extra or lacking else "another order")
    return problems, any(outcome == "xfail" for outcome, _ in points)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cases", nargs="*", help="names without .zsh (default: all)")
    parser.add_argument("--plugins", type=pathlib.Path, required=True, help="directory of the original plugins")
    options = parser.parse_args()

    paths = sorted((options.plugins / "zsh-syntax-highlighting/highlighters/main/test-data").glob("*.zsh"))
    paths = [path for path in paths if not options.cases or path.stem in options.cases]
    paths = [other if (other := live.HERE / "adapted" / path.name).exists() else path for path in paths]
    if not paths:
        sys.exit("no such cases")
    started = time.monotonic()
    failed = known = 0
    with tempfile.TemporaryDirectory(prefix="blood-zsh-cases.") as tmp, \
         concurrent.futures.ProcessPoolExecutor(4) as pool:
        tmp = pathlib.Path(tmp).resolve()
        for path, job in [(path, pool.submit(check, path, options.plugins, tmp)) for path in paths]:
            problems, is_known = job.result()
            known += is_known
            failed += bool(problems)
            for problem in problems:
                print(f"FAIL: {path.stem}: {problem}")
    print(f"{len(paths) - failed} of {len(paths)} cases give the original's regions, among them {known} "
          f"that it gets wrong itself, in {time.monotonic() - started:.1f} s")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
