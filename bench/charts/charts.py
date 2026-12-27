#!/usr/bin/env python3
"""Draw the README's benchmark graphs from the measurements of scripts/bench.sh.

Usage: charts.py RESULTS.json README.md OUT_DIR

Writes keystroke and history, each as NAME[-narrow]-{light,dark}.svg, to OUT_DIR, and puts the
<picture> blocks and the numbers between the two `bench` comments of README.md. Standard library only.
"""
import base64
import json
import math
import sys
import textwrap
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
CH = 0.6  # width of a character in em, the same in OpenMono, Menlo, Consolas and DejaVu Sans Mono

# Blood's own colours. Dark: site/vendor/landing-base/src/landing/landing.css and site/changelog.css.
# Light: its site has none, so these are the light inks of pkg/ui/tokens/theme.blood with the logo's red.
THEMES = {
    "dark": {"ground": "#0a0a0a", "ink": "#e6e6e6", "quiet": "#a3a3a3", "grey": "#8a8a8a", "hatch": "#5c5c5c",
             "rule": "#262626", "red": "#dc1f3a", "red_text": "#ff4258", "from": "#b8162e", "to": "#e8324c"},
    "light": {"ground": "#ffffff", "ink": "#1e2227", "quiet": "#4e5359", "grey": "#73787f", "hatch": "#9a9fa6",
              "rule": "#d4dbe5", "red": "#dc1f3a", "red_text": "#dc1f3a", "from": "#b8162e", "to": "#e8324c"},
}


# ---------------------------------------------------------------- numbers

def number(ms):
    """Two significant digits, down to the microsecond that $EPOCHREALTIME resolves."""
    return f"{ms:.0f}" if ms >= 10 else f"{ms:.1f}" if ms >= 1 else f"{ms:.2f}" if ms >= 0.1 else f"{ms:.3f}"


def difference(blood, zsh):
    """Return the text for a pair of times and whether blood-zsh is the slower one."""
    factor = max(blood, zsh) / min(blood, zsh)
    if factor < 1.05:
        return "same", False
    return f"{factor:.{0 if factor >= 9.95 else 1}f}× {'slower' if blood > zsh else 'faster'}", blood > zsh


BOTH, SUGGESTIONS, HIGHLIGHTING = "both originals", "zsh-autosuggestions", "zsh-syntax-highlighting"


def read(source):
    """The graphs' data, in ms. blood-zsh always does both jobs, also where one original is alone."""
    results = json.loads(Path(source).read_text())
    cells = {(cell["config"], cell["history"]): cell for cell in results["results"]}
    configs = {BOTH: "both", SUGGESTIONS: "zsh-autosuggestions", HIGHLIGHTING: "zsh-syntax-highlighting"}
    ms = lambda cell, *q: {name: cell[name] / 1000 for name in q}

    def row(work, kind, original, **more):
        def pick(config):
            cell = cells[config, 10_000]
            return {"every": cell["idle"], "prompt": cell["prompt"], **cell["kinds"]}[kind]
        return {"work": work, "original": original, **more,
                "blood": ms(pick("blood-zsh"), "p50", "p95"), "zsh": ms(pick(configs[original]), "p50", "p95")}

    def case(name, get):
        sizes = sorted({size for _, size in cells})
        times = lambda config: [get(cells[config, size])["p50"] / 1000 for size in sizes]
        return {"case": name, "entries": sizes, "blood": times("blood-zsh"), "zsh": times("zsh-autosuggestions")}

    return {
        "machine": f"{results['machine']}, macOS {results['macos']}, zsh {results['zsh']}.",
        "typed": "10,000 history entries. "
                 f"{cells['blood-zsh', 10_000]['idle']['n']:,} keys, 40 commands typed key by key.",
        "keystroke": [
            row("every key", "every", BOTH, headline="together, over all keys"),
            row("a new suggestion", "found", BOTH),
            row("along a suggestion", "along", BOTH),
            row("no suggestion any more", "miss", BOTH),
            row("every key", "every", HIGHLIGHTING),
            row("every key", "every", SUGGESTIONS),
            row("along a suggestion", "along", SUGGESTIONS),
        ],
        "history": [
            case("until a new suggestion shows", lambda cell: cell["shown"]),
            case("the first key without a match", lambda cell: cell["kinds"]["miss"]),
        ],
        "table": [row("a new prompt", "prompt", BOTH), row("a new prompt", "prompt", HIGHLIGHTING)],
    }


# ---------------------------------------------------------------- drawing

class Sheet:
    def __init__(self, width, theme):
        self.width, self.color, self.parts = width, THEMES[theme], []

    def text(self, x, y, text, size=14, fill="ink", anchor="start", extra=""):
        self.parts.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{self.color[fill]}" '
                          f'text-anchor="{anchor}"{extra}>{escape(text)}</text>')

    def prose(self, y, text, size=14, indent=0.0, leading=20):
        """Quiet text broken to the sheet's width, the first line `indent` px in. Returns the y of the last line."""
        pad, cell = self.width * 0.03, size * CH
        skip = math.ceil(indent / cell)
        for i, line in enumerate(textwrap.wrap(text, int((self.width - 2 * pad) / cell), initial_indent=" " * skip)):
            y += leading if i else 0
            self.text(pad if i else pad + indent, y, line.lstrip(), size, "quiet")
        return y

    def rect(self, x, y, w, h, fill, extra=""):
        self.parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{fill}"{extra}/>')

    def line(self, x1, y1, x2, y2, color, width=1.0):
        self.parts.append(f'<path d="M{x1:.1f} {y1:.1f}L{x2:.1f} {y2:.1f}" stroke="{self.color[color]}" '
                          f'stroke-width="{width}" fill="none"/>')

    def dot(self, x, y, color, hollow, ring=True):
        if ring:  # a gap in the ground's colour keeps a dot readable where lines cross
            self.parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6.5" fill="{self.color["ground"]}"/>')
        fill, radius = (self.color["ground"], 3.5) if hollow else (self.color[color], 4.5)
        self.parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius}" fill="{fill}" '
                          f'stroke="{self.color[color]}" stroke-width="{2 if hollow else 0}"/>')

    def stamp(self, x, y, text, size=19):
        """Bold capitals on worn red ink. Returns the width. 19 px bold is large text for WCAG."""
        width = (len(text) + 1) * size * (CH + 0.04)
        self.rect(x, y - size * 0.98, width, size * 1.3, self.color["red"], ' rx="2" filter="url(#worn)"')
        self.text(x + size * CH / 2 + 1, y, text, size, "ground", extra=' font-weight="700" letter-spacing=".04em"')
        return width

    def difference(self, x, y, text, slower, anchor, size=14):
        """Red when blood-zsh is faster. When it is slower, framed in plain ink so that it stands out."""
        x -= 5 if slower and anchor == "end" else 0
        self.text(x, y, text, size, "ink" if slower or text == "same" else "red_text", anchor)
        if slower:
            width = len(text) * size * CH + 10
            left = x - width + 5 if anchor == "end" else x - width / 2
            self.rect(left, y - size * 1.05, width, size * 1.45, "none", f' stroke="{self.color["grey"]}"')

    def head(self, title):
        """Returns the y of its line."""
        self.text(self.width * 0.03, 38, title, 18 if self.width < 600 else 20, extra=' letter-spacing=".04em"')
        return 38

    def svg(self, height, title, description):
        c = self.color
        faces = "".join(
            f'@font-face{{font-family:"Blood charts";font-weight:{weight};src:url(data:font/woff;base64,'
            f'{base64.b64encode(path.read_bytes()).decode()})}}'
            for weight, path in ((400, HERE / "openmono-kinky-regular.woff"), (700, HERE / "openmono-kinky-bold.woff"))
            if path.exists())
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {height:.0f}" width="{self.width}" '
            f'height="{height:.0f}" role="img" aria-labelledby="t d"><title id="t">{escape(title)}</title>'
            f'<desc id="d">{escape(description)}</desc>\n<style>{faces}text{{font-family:"Blood charts",ui-monospace,'
            f'"SF Mono",Menlo,Consolas,"DejaVu Sans Mono",monospace;font-variant-ligatures:none}}</style>\n'
            f'<defs><linearGradient id="ink"><stop stop-color="{c["from"]}"/><stop offset=".78" stop-color="{c["red"]}"/>'
            f'<stop offset="1" stop-color="{c["to"]}"/></linearGradient>'
            f'<pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            f'<path d="M.75 0V6" stroke="{c["hatch"]}" stroke-width="1.5"/></pattern>'
            f'<filter id="worn" x="-12%" y="-25%" width="124%" height="150%" color-interpolation-filters="sRGB">'
            f'<feTurbulence type="fractalNoise" baseFrequency=".055 .085" numOctaves="2" seed="7" result="n"/>'
            f'<feDisplacementMap in="SourceGraphic" in2="n" scale="3.4" xChannelSelector="R" yChannelSelector="G"/>'
            f'</filter></defs>\n<rect width="{self.width}" height="{height:.0f}" fill="{c["ground"]}"/>\n'
            + "\n".join(self.parts) + "\n</svg>\n")


# ---------------------------------------------------------------- latency per keystroke

def linear_ticks(largest):
    step = 10 ** math.floor(math.log10(largest))
    step = next(step * m for m in (0.2, 0.5, 1, 2, 5) if largest / (step * m) <= 5)
    return [i * step for i in range(math.ceil(largest / step - 1e-9) + 1)]


def keystroke(data, theme, width):
    s = Sheet(width, theme)
    narrow = width < 600
    pad, right = width * 0.03, width * 0.97
    small = 12 if narrow else 13
    y = s.head("LATENCY PER KEYSTROKE")

    lead = next(row for row in data["keystroke"] if "headline" in row)
    text, slower = difference(lead["blood"]["p50"], lead["zsh"]["p50"])
    y += 38
    if text == "same" or slower:
        y = s.prose(y, f"{text} {'speed as' if text == 'same' else 'than'} {lead['original']} {lead['headline']}.")
    else:
        factor, word = text.split(" ")
        used = s.stamp(pad, y, factor)
        y = s.prose(y, f"{word} than {lead['original']} {lead['headline']}.", indent=used + 9, leading=24)

    column = 8 * small * CH
    difference_right = right
    p95_right = right if narrow else right - 122
    p50_right = p95_right - column
    bar_left = pad if narrow else pad + 28 * small * CH
    bar_right = p50_right - column + 4
    ticks = linear_ticks(max(r[side]["p95"] for r in data["keystroke"] for side in ("blood", "zsh")))
    scale = (bar_right - bar_left) / ticks[-1]

    y += 42
    s.rect(bar_left, y - 9, 14, 9, "url(#ink)")
    s.text(bar_left + 20, y, "blood-zsh", small, "red_text")
    x = bar_left + 20 + 11 * small * CH
    s.rect(x + 0.5, y - 9, 14, 9, "url(#hatch)", f' stroke="{s.color["grey"]}"')
    s.text(x + 21, y, "original", small, "quiet")
    s.text(p50_right, y, "p50 ms", small, "quiet", "end")
    s.text(p95_right, y, "p95 ms", small, "quiet", "end")

    top = y + 14
    row_height = 84 if narrow else 58
    bottom = top + row_height * len(data["keystroke"]) + 4
    for tick in ticks:
        x = bar_left + tick * scale
        s.line(x, top, x, bottom, "rule")
        label = f"{tick:g}" + (" ms" if tick == ticks[-1] else "")
        s.text(x, bottom + 18, label, small, "quiet", "start" if tick == 0 else "end" if tick == ticks[-1] else "middle")

    for i, row in enumerate(data["keystroke"]):
        upper = top + i * row_height + (50 if narrow else 20)
        text, slower = difference(row["blood"]["p50"], row["zsh"]["p50"])
        if narrow:
            for dy, words, size, fill in ((-32, row["work"], 14, "ink"), (-16, "vs " + row["original"], small, "quiet")):
                s.rect(pad - 1, upper + dy - 12, len(words) * size * CH + 6, 16, s.color["ground"])
                s.text(pad, upper + dy, words, size, fill)
            s.difference(difference_right, upper - 32, text, slower, "end")
        else:
            s.text(pad, upper + 5, row["work"])
            s.text(pad, upper + 23, "vs " + row["original"], small, "quiet")
            s.difference(difference_right, upper + 14, text, slower, "end")
        for side, middle, fill, edge in (("blood", upper, "url(#ink)", "red"), ("zsh", upper + 18, "url(#hatch)", "grey")):
            p50, p95 = row[side]["p50"], row[side]["p95"]
            # A bar thinner than 2 px would vanish. Drawing it wider only ever overstates the time.
            tip, reach = bar_left + max(p50 * scale, 2), bar_left + max(p95 * scale, 4)
            if side == "zsh":
                s.rect(bar_left, middle - 6, tip - bar_left, 12, s.color["ground"])
                s.rect(bar_left + 0.5, middle - 5.5, tip - bar_left - 1, 11, fill, f' stroke="{s.color["grey"]}"')
            else:
                s.rect(bar_left, middle - 6, tip - bar_left, 12, fill)
            s.line(tip, middle, reach, middle, edge, 1.5)
            s.line(reach, middle - 5, reach, middle + 5, edge, 1.5)
            ink = "ink" if side == "blood" else "quiet"
            s.text(p50_right, middle + 5, number(p50), 14, ink, "end")
            s.text(p95_right, middle + 5, number(p95), 14, ink, "end")

    y = bottom + 46
    y = s.prose(y, "until zsh is ready for the next key. bar: median (p50). line: 95th percentile (p95). shorter is better. "
                   "blood-zsh always suggests and highlights, also where one original is alone.", small)
    y = s.prose(y + 20, f"{data['machine']} {data['typed']}", small)
    return s.svg(y + 22, "Latency per keystroke", describe_keystroke(data))


def describe_keystroke(data):
    return "Median and 95th percentile in milliseconds. " + " ".join(
        f"{r['work'].capitalize()}: blood-zsh {number(r['blood']['p50'])} and {number(r['blood']['p95'])}, "
        f"{r['original']} {number(r['zsh']['p50'])} and {number(r['zsh']['p95'])}, "
        f"{difference(r['blood']['p50'], r['zsh']['p50'])[0]}." for r in data["keystroke"])


# ---------------------------------------------------------------- latency by history size

def gaps(xs, blood, zsh):
    """Yield the areas between the two lines, in pixels, where blood-zsh is the lower and faster one."""
    for i in range(len(xs) - 1):
        (x1, x2), (b1, b2), (z1, z2) = xs[i:i + 2], blood[i:i + 2], zsh[i:i + 2]
        d1, d2 = b1 - z1, b2 - z2      # y grows downward: positive where blood-zsh is faster
        if d1 <= 0 and d2 <= 0:
            continue
        if d1 * d2 < 0:
            t = d1 / (d1 - d2)
            cross = (x1 + t * (x2 - x1), b1 + t * (b2 - b1))
            yield [(x1, z1), cross, (x1, b1)] if d1 > 0 else [cross, (x2, z2), (x2, b2)]
        else:
            yield [(x1, z1), (x2, z2), (x2, b2), (x1, b1)]


def panel(s, case, left, right, y, low, high, small):
    """Draw one case with its table below. Returns the y of the last line."""
    s.text(left, y, case["case"])
    gutter = left + 13 * small * CH
    top, bottom = y + 26, y + 206
    half = 6 * small * CH
    first, last = math.log10(case["entries"][0]), math.log10(case["entries"][-1])
    at_x = lambda n: gutter + half + (math.log10(n) - first) / (last - first) * (right - gutter - 2 * half)
    at_y = lambda ms: bottom - (math.log10(ms) - low) / (high - low) * (bottom - top)

    for decade in range(low, high + 1):
        s.line(gutter, at_y(10 ** decade), right, at_y(10 ** decade), "rule")
        s.text(gutter - 8, at_y(10 ** decade) + 4, f"{10.0 ** decade:g} ms", small, "quiet", "end")

    xs = [at_x(n) for n in case["entries"]]
    lines = {side: [at_y(v) for v in case[side]] for side in ("blood", "zsh")}
    for area in gaps(xs, lines["blood"], lines["zsh"]):
        s.parts.append('<path d="M' + "L".join(f"{x:.1f} {v:.1f}" for x, v in area) + 'Z" fill="url(#hatch)" opacity=".55"/>')
    rows = (("zsh", "original", "grey", "quiet"), ("blood", "blood-zsh", "red", "ink"))
    for side, _, color, _ in rows:
        points = "L".join(f"{x:.1f} {v:.1f}" for x, v in zip(xs, lines[side]))
        s.parts.append(f'<path d="M{points}" fill="none" stroke="{s.color[color]}" stroke-width="2.5" stroke-linejoin="round"/>')
    for x, *ends in zip(xs, lines["zsh"], lines["blood"]):  # the faster one lies on top
        for v, (side, _, color, _) in sorted(zip(ends, rows), key=lambda end: end[0]):
            s.dot(x, v, color, side == "zsh")

    y = bottom + 30
    s.text(left, y, "entries", small, "quiet")
    for x, n in zip(xs, case["entries"]):
        s.text(x, y, f"{n:,}", small, "quiet", "middle")
    for side, name, color, ink in reversed(rows):
        y += 22
        s.line(left, y - 4.5, left + 18, y - 4.5, color, 2.5)
        s.dot(left + 9, y - 4.5, color, side == "zsh", ring=False)
        s.text(left + 25, y, name, small, "red_text" if side == "blood" else "quiet")
        for x, v in zip(xs, case[side]):
            s.text(x, y, number(v), 14, ink, "middle")
    y += 2
    texts = [difference(b, z) for b, z in zip(case["blood"], case["zsh"])]
    for word, wanted in (("faster", False), ("slower", True)):
        if any(slower == wanted for _, slower in texts):
            y += 24
            s.text(left, y, word, small, "ink" if wanted else "quiet")
            for x, (text, slower) in zip(xs, texts):
                if slower == wanted:
                    s.difference(x, y, text.split(" ")[0], slower, "middle", 14)
    return y


def history(data, theme, width):
    s = Sheet(width, theme)
    narrow = width < 600
    pad, right = width * 0.03, width * 0.97
    small = 12 if narrow else 13
    cases = data["history"]
    pairs = [(b, z) for case in cases for b, z in zip(case["blood"], case["zsh"])]
    slower = sum(difference(b, z)[1] for b, z in pairs)
    verdict = f"the original is faster in {slower} of {len(pairs)} cases." if slower else "blood-zsh is never slower."
    y = s.prose(s.head("LATENCY BY HISTORY SIZE") + 34,
                f"against zsh-autosuggestions alone, while blood-zsh highlights, too. {verdict}")

    values = [v for pair in pairs for v in pair]
    low = math.floor(math.log10(min(values)) + 1e-9)
    high = max(low + 1, math.ceil(math.log10(max(values)) - 1e-9))
    y += 42
    if narrow:
        for case in cases:
            y = panel(s, case, pad, right, y, low, high, small) + 50
        y -= 14
    else:
        gap = 36
        each = (right - pad - gap * (len(cases) - 1)) / len(cases)
        y = max(panel(s, case, pad + i * (each + gap), pad + i * (each + gap) + each, y, low, high, small)
                for i, case in enumerate(cases)) + 40
    y = s.prose(y, "median (p50) in ms. log scale: each line is 10× the one below. hatched: blood-zsh is faster.", small)
    y = s.prose(y + 20, data["machine"], small)
    return s.svg(y + 22, "Suggestion latency by history size", describe_history(data))


def describe_history(data):
    return "Median milliseconds, blood-zsh against zsh-autosuggestions alone. " + " ".join(
        f"{case['case'].capitalize()}: " + "; ".join(
            f"{n:,} entries, {number(b)} against {number(z)}, {difference(b, z)[0]}"
            for n, b, z in zip(case["entries"], case["blood"], case["zsh"])) + "." for case in data["history"])


# ---------------------------------------------------------------- files

def picture(name, alt):
    sources = "\n".join(
        f'  <source media="(prefers-color-scheme: {theme}){query}" srcset="docs/assets/{name}{suffix}-{theme}.svg">'
        for query, suffix in ((" and (max-width: 767px)", "-narrow"), ("", "")) for theme in ("dark", "light"))
    return f'<picture>\n{sources}\n  <img src="docs/assets/{name}-light.svg" alt="{escape(alt)}">\n</picture>\n'


def main(source, readme, target):
    if len({result["history"] for result in json.loads(Path(source).read_text())["results"]}) < 2:
        raise SystemExit(f"{source} is from a quick run, with one history size: run scripts/bench.sh without --quick")
    data = read(source)
    readme, target = Path(readme), Path(target)
    target.mkdir(parents=True, exist_ok=True)
    for name, draw in (("keystroke", keystroke), ("history", history)):
        for theme in THEMES:
            for suffix, width in (("", 830), ("-narrow", 400)):
                (target / f"{name}{suffix}-{theme}.svg").write_text(draw(data, theme, width))
    table = ["| | blood-zsh p50 / p95 | original p50 / p95 | difference |", "|---|--:|--:|--:|"] + [
        f"| {r['work']}, vs {r['original']} | {number(r['blood']['p50'])} / {number(r['blood']['p95'])} ms | "
        f"{number(r['zsh']['p50'])} / {number(r['zsh']['p95'])} ms | {difference(r['blood']['p50'], r['zsh']['p50'])[0]} |"
        for r in data["keystroke"] + data["table"]]
    start, end = "<!-- bench: written by bench/charts/charts.py -->\n", "<!-- /bench -->"
    before, rest = readme.read_text().split(start)
    readme.write_text(before + start + "\n".join([
        picture("keystroke", describe_keystroke(data)), picture("history", describe_history(data)),
        "<details>\n<summary>The numbers</summary>\n", *table, "", f"{data['machine']} {data['typed']}", "\n</details>\n"]) + end + rest.split(end)[1])


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
