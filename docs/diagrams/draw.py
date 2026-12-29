# /// script
# requires-python = ">=3.11"
# dependencies = ["fonttools[woff]", "pillow"]
# ///
"""Draw the README's pictures from ``example.json`` and ``extras.json``, each for light and dark pages.

    uv run docs/diagrams/draw.py

Every line, score and count is the engine's own. The fonts (SIL Open Font License)
are cut down to the letters used and stored in the pictures, because an image on
GitHub cannot load anything.
"""
from __future__ import annotations

import base64
import gzip
import io
import json
import math
import re
from html import escape
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

HERE = Path(__file__).parent
DATA = json.loads((HERE / "example.json").read_text(encoding="utf-8"))
EXTRAS = json.loads((HERE / "extras.json").read_text(encoding="utf-8"))
LOG: list[str] = DATA["log"]
REPORT = (HERE / "pytest.txt").read_text(encoding="utf-8").rstrip("\n").split("\n")
FONTS = HERE.parent / "page/fonts"
MONO, SANS = FONTS / "JetBrainsMono-Regular.woff2", FONTS / "Geist-Variable.woff2"

THEMES = {
    "dark": {"ink": "#F0F3F3", "muted": "#9FB0B4", "faint": "#33454A", "panel": "#0E1314", "edge": "#2C3B40",
             "answer": "#EBCA97", "rule": "#F0745F", "beside": "#74B6CD", "db": "#74B6CD", "stripe": "#3A5963", "wash": "0.13"},
    "light": {"ink": "#1A2022", "muted": "#5A696D", "faint": "#CBD5D7", "panel": "#F8FAFA", "edge": "#D5DEDF",
              "answer": "#9A6412", "rule": "#C23B27", "beside": "#1F718E", "db": "#1F718E", "stripe": "#A9BFC5", "wash": "0.11"},
}
KINDS = ("answer", "rule", "beside")
MARKER = re.compile(r"… \[lines (\d+)-(\d+) omitted")
SECONDS = 15
START = 6  # the loop begins with the finished picture, so that nobody meets an empty one


def font(path: Path, name: str, text: str, weight: int | None = None) -> str:
    face = TTFont(path)
    if weight:
        from fontTools.varLib.instancer import instantiateVariableFont

        face = instantiateVariableFont(face, {"wght": weight})
    options = subset.Options(flavor="woff2", layout_features=["kern"], desubroutinize=True)
    cut = subset.Subsetter(options)
    cut.populate(text=text)
    cut.subset(face)
    face.flavor = "woff2"
    out = io.BytesIO()
    face.save(out)
    data = base64.b64encode(out.getvalue()).decode()
    return f"@font-face{{font-family:{name};font-weight:{weight or 400};src:url(data:font/woff2;base64,{data}) format('woff2')}}"


def reasons(case: str) -> dict[int, str]:
    """Why each line stayed: by rule, by a high score, or because it is close to such a line."""
    scores = DATA[case]["scores"]
    kept = {n: "answer" if scores[n - 1] >= 0.5 else "beside" for why in ("answer", "beside") for n in DATA[case][why]}
    kept |= dict.fromkeys(DATA[case]["rule"], "rule")
    cursor = 1
    for text in DATA[case]["out"].split("\n"):
        if found := MARKER.match(text):
            cursor = int(found[2]) + 1
        elif cursor <= len(LOG) and text == LOG[cursor - 1]:
            kept.setdefault(cursor, "beside")  # a gap so short that the engine printed the line itself
            cursor += 1
    main = [n for n, why in kept.items() if why != "beside"]
    assert case != "backup" or all(min(abs(n - m) for m in main) <= 4 for n in kept)
    return dict(sorted(kept.items()))


ERROR = next(n for n, line in enumerate(LOG, 1) if " ERROR " in line)


def shown(case: str) -> list[tuple[int, str, str]]:
    """What the model reads: (line number or 0, text, reason or marker)."""
    why, out, cursor = reasons(case), [], 1
    for text in DATA[case]["out"].split("\n"):
        if text.startswith("Full output:"):
            out.append((0, text, "ref"))
        elif found := MARKER.match(text):
            out.append((0, text, "marker"))
            cursor = int(found[2]) + 1
        elif cursor in why:
            assert LOG[cursor - 1] == text
            out.append((cursor, text, why[cursor]))
            cursor += 1
    assert [n for n, _, _ in out if n] == sorted(why)
    return out


class Picture:
    def __init__(self, width: int, height: int, theme: dict[str, str], title: str):
        self.w, self.h, self.c, self.title = width, height, theme, title
        self.css: list[str] = []
        self.body: list[str] = []

    def text(self, x: float, y: float, value: str, color: str, size: float, *, mono: bool = False, weight: int = 400, anchor: str = "start", extra: str = "") -> None:
        kind = "m" if mono else {400: "s", 600: "b"}[weight]
        at = f' text-anchor="{anchor}"' if anchor != "start" else ""
        self.body.append(f'<text class="{kind}" x="{x:g}" y="{y:g}" fill="{color}" font-size="{size:g}"{at} {extra}>{escape(value)}</text>')

    def rect(self, x: float, y: float, w: float, h: float, fill: str, *, r: float = 0, extra: str = "") -> None:
        self.body.append(f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}"' + (f' rx="{r:g}"' if r else "") + f' fill="{fill}" {extra}/>')

    def phone(self, draw) -> None:
        """A second layout, 480 units wide, that takes over where the picture is shown small."""
        wide, self.body = self.body, []
        draw(self)
        self.body = ['<g class="wide">', *wide, "</g>", f'<g class="phone" transform="scale({self.w / 480:.5f})">', *self.body, "</g>"]
        self.css.append(".phone{display:none}@media (max-width:600px){.wide{display:none}.phone{display:inline}}")

    def save(self, name: str) -> None:
        body = "\n".join(self.body)
        chars = "".join(sorted(set(re.sub(r"<[^>]+>", "", body).replace("&amp;", "&").replace("&gt;", ">").replace("&lt;", "<").replace("&quot;", '"').replace("&#x27;", "'")) - {"\n"}))
        faces = [font(MONO, "M", chars), font(SANS, "S", chars, 400), font(SANS, "S", chars, 600)]
        style = "\n".join([
            *faces,
            "text{white-space:pre}.m{font-family:M,ui-monospace,monospace}.s,.b{font-family:S,system-ui,sans-serif}.b{font-weight:600}",
            *self.css,
            "@media (prefers-reduced-motion:reduce){*{animation:none!important}}",
        ])
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{escape(self.title)}">\n<style>{style}</style>\n{body}\n</svg>\n'
        (HERE / name).write_text(svg, encoding="utf-8")
        print(f"{name}: {len(svg) / 1000:.0f} KB")


def percent(seconds: float) -> str:
    return f"{100 * seconds / SECONDS:.2f}%"


def one_tool_call(theme: str) -> None:
    """The whole call as a loop: it prints, each line is judged, the kept ones become the answer."""
    c = THEMES[theme]
    case = DATA["backup"]
    why, out = reasons("backup"), shown("backup")
    count = {kind: sum(w == kind for w in why.values()) for kind in KINDS}
    px, py, row, size = 430, 104, 17.55, 12.9
    foot = py + 40 + len(out) * row + 34
    p = Picture(1000, round(foot + 72), c, f"One tool call. {len(LOG)} log lines go in, {len(why)} come out: {count['answer']} answer the question, {count['rule']} are the error and the last two lines, {count['beside']} are around them. Oracle AI Database keeps all {len(LOG)}.")
    top, left = 146, 24
    pitch = (foot - 30 - top) / len(LOG)
    end = (len(LOG) - 1) * pitch
    scan, fly = 1.1, 2.4  # seconds: judging starts, kept lines start to move
    p.css.append(
        f".k{{animation:{SECONDS}s linear calc(var(--d,0s) - {START}s) infinite both}}"
        # Reveal the log from the top, as a terminal prints it.
        f"@keyframes print{{0%,{percent(0.3)}{{transform:scaleY(0)}}{percent(1.0)},{percent(14.4)}{{transform:scaleY(1)}}{percent(14.7)},100%{{transform:scaleY(0)}}}}"
        f"@keyframes sweep{{0%,{percent(scan)}{{transform:translateY(0);opacity:0}}{percent(scan + 0.1)}{{opacity:1}}{percent(scan + 1.2)}{{transform:translateY({end:.0f}px);opacity:1}}{percent(scan + 1.4)},100%{{transform:translateY({end:.0f}px);opacity:0}}}}"
        f"@keyframes late{{0%,{percent(fly + 0.9)}{{opacity:0}}{percent(fly + 1.3)},{percent(14.3)}{{opacity:1}}{percent(14.6)},100%{{opacity:0}}}}"
        f"@keyframes judged{{0%,{percent(scan + 0.2)}{{opacity:0}}{percent(scan + 0.7)},{percent(14.3)}{{opacity:1}}{percent(14.6)},100%{{opacity:0}}}}"
        f"@keyframes mark{{0%,{percent(scan)}{{opacity:0}}{percent(scan + 0.12)},{percent(13.0)}{{opacity:1}}{percent(13.2)},100%{{opacity:0}}}}"
        f"@keyframes fly{{0%,{percent(fly)}{{transform:var(--from);opacity:0}}{percent(fly + 0.12)}{{transform:var(--from);opacity:1;animation-timing-function:cubic-bezier(.4,0,.1,1)}}{percent(fly + 1.0)},{percent(14.0)}{{transform:none;opacity:1}}{percent(14.3)},100%{{transform:none;opacity:0}}}}"
    )
    # The question and the call.
    p.text(24, 42, ">", c["db"], 25, mono=True)
    p.text(54, 42, case["question"], c["ink"], 25, mono=True)
    p.text(24, 78, f"To answer that, the agent runs {case['command']}.", c["muted"], 17)
    # Left: every line of the log, one stripe each.
    p.text(left, top - 18, f"The log, {len(LOG)} lines", c["ink"], 17, weight=600)
    p.body.append(f'<g class="k" style="animation-name:print;transform-origin:0 {top}px">')
    for i, line in enumerate(LOG):
        p.rect(left, round(top + i * pitch, 2), len(line) * 3, round(pitch * 0.62, 2), c["faint"])
    p.body.append("</g>")
    for n, reason in why.items():
        delay = 1.1 * (n - 1) / len(LOG)
        p.rect(left, round(top + (n - 1) * pitch, 2), len(LOG[n - 1]) * 3, round(pitch * 0.8, 2), c[reason], extra=f'class="k" style="animation-name:mark;--d:{delay:.2f}s"')
    p.rect(left - 8, top - 1, 212, 2, c["ink"], extra='class="k" style="animation-name:sweep"')
    # Middle: why a line stays.
    x = 258
    says = {"answer": ["answer", "the question"], "rule": ["the error and", "the last two lines"], "beside": ["the lines", "around them"]}
    p.body.append('<g class="k" style="animation-name:judged">')
    for i, reason in enumerate((*KINDS, "cut")):
        y = top + 34 + i * 118
        color, number = (c["muted"], len(LOG) - len(why)) if reason == "cut" else (c[reason], count[reason])
        p.rect(x, y - 24, 4, 84, c["faint"] if reason == "cut" else color, r=2)
        p.text(x + 18, y + 4, str(number), color, 34, weight=600)
        for j, words in enumerate(says.get(reason, ["cut, but kept", "in the database"])):
            p.text(x + 18, y + 30 + j * 21, words, c["muted"] if reason == "cut" else c["ink"], 16)
    p.body.append("</g>")
    # Right: what the model reads.
    late = lambda: p.body.append(p.body.pop().replace('class="', 'style="animation-name:late" class="k ', 1))  # noqa: E731
    p.rect(px, py, 546, 40 + len(out) * row + 12, c["panel"], r=10, extra=f'stroke="{c["edge"]}" stroke-width="1.5"')
    p.text(px + 20, py + 29, "What the model reads", c["ink"], 17, weight=600)
    p.text(px + 526, py + 29, f"{len(why)} lines", c["ink"], 17, weight=600, anchor="end")
    late()
    for i, (n, words, kind) in enumerate(out):
        y = py + 56 + i * row
        if n:
            start = f"translate({left - (px + 20):.0f}px,{top + (n - 1) * pitch - y + 2:.0f}px) scale(.4,.12)"
            strong = kind == "answer" or n == ERROR
            p.body.append(f'<g class="k" style="--from:{start};animation-name:fly;--d:{i * 0.012:.2f}s;transform-origin:{px + 20}px {y:.0f}px">')
            if strong:
                p.rect(px + 8, y - 13, 530, row, c[kind], r=3, extra=f'opacity="{c["wash"]}"')
            p.text(px + 20, y, words, c[kind] if strong else c["muted"], size, mono=True)
            p.body.append("</g>")
        else:
            p.text(px + 20, y, words, c["db"], size, mono=True)
            late()
    # Below: the database keeps the original.
    p.rect(24, foot, 952, 54, c["panel"], r=10, extra=f'stroke="{c["db"]}" stroke-width="1.5"')
    p.text(46, foot + 34, "Oracle AI Database", c["db"], 17, weight=600)
    p.text(212, foot + 34, f"keeps all {len(LOG)} lines. The model can read any of them back.", c["ink"], 17)
    p.text(954, foot + 34, f"{case['chars']:,} to {case['out_chars']:,} characters", c["db"], 17, weight=600, anchor="end")
    late()
    p.phone(one_tool_call_phone)
    p.save(f"one-tool-call-{theme}.svg")


def one_tool_call_phone(p: Picture) -> None:
    """The same call for a narrow page: still, and only the lines that stand out."""
    c, case = p.c, DATA["backup"]
    why, out = reasons("backup"), shown("backup")
    p.text(8, 26, "> " + case["question"], c["ink"], 23.5, mono=True)
    says = {"answer": "answer it", "rule": "error, end", "beside": "around them", "cut": "cut"}
    for i, kind in enumerate((*KINDS, "cut")):
        x, color = 8 + i * 124, c["muted"] if kind == "cut" else c[kind]
        p.rect(x, 48, 4, 58, c["faint"] if kind == "cut" else color, r=2)
        p.text(x + 13, 76, str(sum(w == kind for w in why.values()) or len(LOG) - len(why)), color, 31, weight=600)
        p.text(x + 13, 101, says[kind], c["ink"], 16.5)
    p.rect(8, 118, 464, 196, c["panel"], r=9, extra=f'stroke="{c["edge"]}" stroke-width="1.5"')
    p.text(22, 144, f"The model reads {len(why)} of {len(LOG)} lines, such as", c["ink"], 17, weight=600)
    y = 175
    for n, words, kind in out:
        if kind == "answer" or n == ERROR:
            p.text(22, y, words.split(" ", 2)[2] if n != ERROR else words.split(" ", 1)[1].split(": 401")[0], c[kind], 15.5, mono=True)
            if n != ERROR:
                p.text(22, y + 19, "⋮", c["db"], 14, mono=True)
            y += 41
    p.text(8, 340, f"Oracle AI Database keeps all {len(LOG)} lines.", c["db"], 18, weight=600)
    p.text(8, 363, f"{case['chars']:,} to {case['out_chars']:,} characters", c["ink"], 17)


NAMES = {58: "ada changed her email", 118: "nightly backup finished", ERROR: "token refresh failed", 163: "new-checkout switched on"}
ASKED = {
    "backup": (118, "Did the nightly", "backup finish?"),
    "checkout": (163, "Who switched on", "the new checkout?"),
    "email": (58, "When did ada change", "her email address?"),
}


def verdict(case: str, n: int, best: int) -> str:
    score = DATA[case]["scores"][n - 1]
    if n == ERROR:
        return "an error goes first"
    return f"{score:.2f}, answers it" if n == best else f"{score:.2f}, {'stays' if n in reasons(case) else 'no room left' if score >= 0.24 else 'cut'}"


def three_questions(theme: str) -> None:
    """The same log under three questions, with the score of the four lines that say something."""
    c = THEMES[theme]
    p = Picture(1000, 566, c, f"The same {len(LOG)} lines under three questions. Each question lights the line that answers it; the error stays every time.")
    top, height = 92, 436
    pitch = height / len(LOG)
    for k, (case, (best, first, second)) in enumerate(ASKED.items()):
        why, x = reasons(case), 24 + k * 326
        assert f"{first} {second}" == DATA[case]["question"]
        p.text(x, 28, ">", c["db"], 18, mono=True)
        p.text(x + 22, 28, first, c["ink"], 18, mono=True)
        p.text(x + 22, 52, second, c["ink"], 18, mono=True)
        for n, line in enumerate(LOG, 1):
            p.rect(x, round(top + (n - 1) * pitch, 2), len(line) * 2.2, round(pitch * (0.85 if n in why else 0.62), 2), c[why[n]] if n in why else c["faint"])
        for n, name in NAMES.items():
            y = top + (n - 1) * pitch
            kind = "answer" if n == best else "rule" if n == ERROR else "muted"
            p.text(x + 146, y + 1, name, c[kind], 13.5, weight=600 if n in (best, ERROR) else 400)
            p.text(x + 146, y + 19, verdict(case, n, best), c[kind], 13)
        p.text(x, 556, f"{len(why)} of {len(LOG)} lines stay", c["ink"], 16, weight=600)
    p.phone(three_questions_phone)
    p.save(f"three-questions-{theme}.svg")


def three_questions_phone(p: Picture) -> None:
    c = p.c
    for k, (case, (best, _, _)) in enumerate(ASKED.items()):
        y = 24 + k * 92
        p.text(8, y, "> " + DATA[case]["question"], c["ink"], 18.5, mono=True)
        for i, n in enumerate((best, ERROR)):
            kind = "rule" if n == ERROR else "answer"
            p.text(29, y + 27 + i * 24, NAMES[n], c[kind], 17, weight=600)
            p.text(472, y + 27 + i * 24, verdict(case, n, best), c[kind], 17, anchor="end")


def sheet_of_stripes(p: Picture, x: float, top: float, wide: float, high: float, source: list[str], hot, longest: int = 80, apart: float = 0.7) -> None:
    """A whole result, one stripe per line, as wide as the line is long. Of a very long one, every few lines, ``apart`` units from each other."""
    pitch = high / len(source)
    step = math.ceil(apart / pitch)
    paths: dict[str, str] = {}
    for i, line in enumerate(source):
        kind = hot(line)
        if line.strip() and (kind or i % step == 0):
            w = round(min(1, len(line) / longest) * wide, 1)
            tall = 1.7 if kind else pitch * step * 0.6
            paths[kind or "stripe"] = paths.get(kind or "stripe", "") + f"M{x} {top + i * pitch:.2f}h{w:g}v{tall:.2f}h-{w:g}z"
    for kind in sorted(paths, key=lambda k: k != "stripe"):
        p.body.append(f'<path fill="{p.c[kind]}" d="{paths[kind]}"/>')


CLIP = 82  # characters that fit in a panel
Row = tuple[str, str]  # text, colour


def fold(theme: str, name: str, title: str, prints: str, case: dict, keeps: str, source: list[str], rows: list[Row], links: list[tuple[int, int, int, int, str]], hot, phone: list[tuple[int, str, str]], longest: int = 80) -> None:
    """A long result closes around the lines that stay.

    ``links`` are bands from lines of the original to rows on the right: (first line, last line, first row, last row, colour).
    ``phone`` holds the few rows for a narrow page: (line of the original, text, colour).
    """
    c = THEMES[theme]
    row, size, top, left, wide, px = 19.6, 12.6, 62, 24, 176, 322
    high = len(rows) * row + 34
    pitch = high / len(source)
    p = Picture(1000, round(top + high + 14), c, title)
    p.text(left, 26, prints, c["ink"], 17, weight=600)
    p.text(left, 48, f"{case['chars']:,} characters", c["muted"], 15)
    p.text(px, 26, "What the model reads", c["ink"], 17, weight=600)
    p.text(px, 48, f"{case['out_chars']:,} characters, {keeps}", c["answer"], 15, weight=600)
    p.rect(px, top, 1000 - 24 - px, high, c["panel"], r=10, extra=f'stroke="{c["edge"]}" stroke-width="1.5"')
    line_y = lambda i: top + 30 + i * row  # noqa: E731
    for a, b, i, j, color in links:
        y0, y1, y2, y3 = top + (a - 1) * pitch, max(top + b * pitch, top + (a - 1) * pitch + 1.7), line_y(i) - 13.5, line_y(j) + 5.5
        x0, x1 = left + wide + 4, px
        mid = (x0 + x1) / 2
        p.body.append(f'<path d="M{x0} {y0:.1f}C{mid} {y0:.1f} {mid} {y2:.1f} {x1} {y2:.1f}V{y3:.1f}C{mid} {y3:.1f} {mid} {y1:.1f} {x0} {y1:.1f}Z" fill="{c[color]}" opacity="0.34"/>')
    sheet_of_stripes(p, left, top, wide, high, source, hot, longest)
    for i, (words, color) in enumerate(rows):
        p.text(px + 18, line_y(i), words if len(words) <= CLIP else words[: CLIP - 1] + "…", c[color], size, mono=True)

    def narrow(p: Picture) -> None:
        p.text(8, 24, f"{case['chars']:,} characters printed", c["muted"], 17)
        p.text(8, 49, f"{case['out_chars']:,} reach the model", c["answer"], 20, weight=600)
        top, high = 62, max(130, len(phone) * 21.6 - 2)
        sheet_of_stripes(p, 8, top, 70, high, source, hot, longest)
        gap = high / len(phone)
        for i, (n, words, color) in enumerate(phone):
            y, at = top + (i + 0.5) * gap + 5, top + (n - 0.5) * high / len(source)
            p.body.append(f'<path d="M82 {at:.1f}C100 {at:.1f} 100 {y - 5:.1f} 118 {y - 5:.1f}" stroke="{c[color]}" stroke-width="1.2" fill="none" opacity=".6"/>')
            p.text(123, y, words if len(words) <= 41 else words[:40] + "…", c[color], 14.5, mono=True)

    p.phone(narrow)
    p.save(f"{name}-{theme}.svg")


def closing(theme: str) -> None:
    """The README's first picture: a long test report closes around its failures."""
    case = DATA["report"]
    out = case["out"].split("\n")
    first = out[: next(i for i, line in enumerate(out) if not line)]  # the list of tests, up to the first blank line
    start = out.index("    def test_split_keeps_every_cent():")
    summary = next(line for line in out if " failed, " in line)
    rows = [*first, "    ⋮", *out[start : start + 4], "    ⋮", summary, out[-1]]
    hot = lambda line: "rule" if " FAILED  " in line or line.startswith("E       Assert") else ""  # noqa: E731
    color = lambda line: hot(line) or ("db" if line.startswith(("…", "Full")) or "⋮" in line else "ink" if line is summary else "muted")  # noqa: E731
    failed = [n for n, line in enumerate(REPORT, 1) if " FAILED  " in line]
    places = [i for i, line in enumerate(rows) if " FAILED  " in line]
    assert len(failed) == len(places) == 9
    links, k = [], 0
    while k < 9:
        j = k
        while j + 1 < 9 and failed[j + 1] == failed[j] + 1:
            j += 1
        links.append((failed[k], failed[j], places[k], places[j], "rule"))
        k = j + 1
    detail = REPORT.index("    def test_split_keeps_every_cent():") + 1
    links.append((detail, detail + 3, len(first) + 1, len(first) + 4, "rule"))
    fold(
        theme, "closing", f"A test report of {len(REPORT)} lines closes around its nine failures. {case['chars']:,} characters go in, {case['out_chars']:,} reach the model.",
        "What pytest -v prints", case, "with all nine failures and their assertions", REPORT, [(line, color(line)) for line in rows], links, hot,
        [(n, REPORT[n - 1].split("::")[1].split()[0], "rule") for n in failed],
    )


def capture(name: str) -> list[str]:
    """The original of an example that comes from the benchmark."""
    return gzip.decompress((HERE.parents[1] / f"benchmark/filters/captures/{name}.txt.gz").read_bytes()).decode("utf-8").rstrip("\n").split("\n")


def build(theme: str) -> None:
    """A failed image build: the installs close, the step that broke stays whole."""
    case, source = DATA["build"], capture("docker_build_fail")
    out = case["out"].split("\n")
    at = lambda start: next(i for i, line in enumerate(out) if line.startswith(start))  # noqa: E731
    apt, unpack, pip, broke, quote = at("#7 [3/7]"), at("#7 6.432"), at("#9 [5/7]"), at("#10 [6/7]"), at("   5 |")
    picked = [*out[apt : apt + 2], "    ⋮", *out[unpack - 1 : unpack + 2], "    ⋮", *out[pip : pip + 3], "    ⋮", *out[broke : broke + 5], "    ⋮", *out[quote : quote + 3], "    ⋮", out[-1]]
    hot = lambda line: "rule" if "Error: " in line or "ERROR: " in line or ">>>" in line else ""  # noqa: E731
    step = re.compile(r"#\d+ \[\d/\d\]")
    color = lambda line: hot(line) or ("db" if line.startswith(("…", "Full")) or "⋮" in line else "ink" if step.match(line) else "muted")  # noqa: E731
    row = {line: i for i, line in enumerate(picked)}
    line = {text: n for n, text in reversed(list(enumerate(source, 1)))}
    links = [(line[out[i]], line[out[i]], row[out[i]], row[out[i]], "stripe") for i in (apt, unpack, pip)]
    links += [(line[out[broke]], line[out[broke]] + 4, row[out[broke]], row[out[broke]] + 4, "rule"), (line[out[quote]], line[out[quote]] + 2, row[out[quote]], row[out[quote]] + 2, "rule")]
    fold(
        theme, "build", f"A docker build log of {len(source)} lines closes around the step that failed. {case['chars']:,} characters go in, {case['out_chars']:,} reach the model.",
        "What docker build prints", case, "with the step that broke and why", source, [(text, color(text)) for text in picked], links, hot,
        [(line[out[i]], re.sub(r"^#\d+ (?:[\d.]+ )?", "", out[i]), "muted" if i < broke else "ink" if i == broke else "rule") for i in (apt, pip, broke, broke + 3, broke + 4)],
        longest=110,
    )


def issues(theme: str) -> None:
    """Thirty open items on GitHub as JSON become a table with thirty rows."""
    case, source = DATA["issues"], capture("mcp_github_0")
    out = case["out"].split("\n")
    names = out[0].split(") ", 1)[1].split("|")
    pulls = next(i for i, name in enumerate(names) if name.startswith("pull_request"))  # there because the question asks for it
    table = [line.split("|") for line in out if re.match(r"\d+\|", line)]
    assert len(table) == 30
    asked = [i for i, cells in enumerate(table) if cells[pulls]]
    truth = [str(item["number"]) for item in json.loads("\n".join(source)) if item.get("pull_request")]
    assert [table[i][2] for i in asked] == [table[i][pulls] for i in asked] == truth
    shows = sorted({0, 1, 2, 3, 28, 29, *asked})
    title = lambda words: words if len(words) <= 52 else words[:51] + "…"  # noqa: E731
    rows: list[Row] = [("(30 rows) line|…|number|title|…|pull_request.html_url", "ink")]
    links = []
    for k, i in enumerate(shows):
        if k and shows[k - 1] != i - 1:
            rows.append(("    ⋮", "db"))
        cells = table[i]
        end = int(table[i + 1][0]) - 1 if i + 1 < len(table) else len(source)
        links.append((int(cells[0]), end, len(rows), len(rows), "answer" if i in asked else "stripe"))
        rows.append((f"{cells[0]}|…|{cells[2]}|{title(cells[3])}|…|{cells[pulls]}", "answer" if i in asked else "muted"))
    rows += [(line, "db") for line in out if line.startswith(("Same in every", "Fields left", "Full"))]
    fold(
        theme, "issues", f"Thirty open items on GitHub, {len(source):,} lines of JSON, become a table with thirty rows. {case['chars']:,} characters go in, {case['out_chars']:,} reach the model. The {len(asked)} pull requests are marked.",
        "What GitHub sends", case, "with all 30, one row each", source, rows, links, lambda line: "",
        [(int(table[i][0]), "|".join(table[i][2:4]), "answer" if i in asked else "muted") for i in sorted({0, 1, *asked, 29})],
        longest=100,
    )


def workbook(theme: str) -> None:
    """An Excel file on the left, as a person sees it; on the right the text the agent gets."""
    c, case = THEMES[theme], DATA["workbook"]
    out = case["out"].split("\n")
    cells = [line.split("| ", 1)[1].split(" | ") for line in out if re.match(r"\d+\| ", line)][:6]
    head, rest = out[0].rsplit(", ", 1)
    rows = [head + ",", " " + rest, *out[1:]]
    row, top, px, size = 21, 62, 486, 11.7
    high = len(rows) * row + 22
    p = Picture(1000, round(top + high + 14), c, "An Excel workbook with two sheets, and the text that the agent reads instead: every row of both sheets, with dates and percentages.")
    p.text(24, 26, f"The file, {case['path']}", c["ink"], 17, weight=600)
    p.text(24, 48, "most agents cannot open it", c["muted"], 15)
    p.text(px, 26, "What the model reads", c["ink"], 17, weight=600)
    p.text(px, 48, f"{case['out_chars']:,} characters, both sheets", c["answer"], 15, weight=600)
    # The workbook, with its row numbers, column letters and tabs.
    columns, x, tall = (("A", 180), ("B", 58), ("C", 82), ("D", 56), ("E", 46)), 24, 40
    p.rect(x, top, 440, high, c["panel"], r=10, extra=f'stroke="{c["edge"]}" stroke-width="1.5"')
    edge = x + 18
    for letter, w in columns:
        p.text(edge + w / 2, top + 21, letter, c["muted"], 12, anchor="middle")
        edge += w
    for r, values in enumerate(cells):
        y = top + 32 + r * tall
        p.rect(x, y, 440, 1, c["edge"])
        p.text(x + 9, y + 25, str(r + 1), c["muted"], 12, anchor="middle")
        edge = x + 18
        for k, (value, (_, w)) in enumerate(zip(values, columns)):
            p.rect(edge, y, 1, tall, c["edge"])
            number = k in (3, 4)
            p.text(edge + (w - 8 if number else 8), y + 25, value, c["ink"], 12.3, weight=600 if r == 0 else 400, anchor="end" if number else "start")
            edge += w
    bottom = top + 32 + len(cells) * tall
    p.rect(x, bottom, 440, 1, c["edge"])
    p.text(x + 18, bottom + 27, "Launch plan", c["ink"], 13, weight=600)
    p.rect(x + 18, bottom + 35, 74, 2, c["answer"])
    p.text(x + 116, bottom + 27, "Risks", c["muted"], 13)
    p.rect(px, top, 490, high, c["panel"], r=10, extra=f'stroke="{c["edge"]}" stroke-width="1.5"')
    for i, line in enumerate(rows):
        p.text(px + 16, top + 26 + i * row, line, c["db" if i < 2 else "ink" if line.startswith("##") else "muted"], size, mono=True)

    def narrow(p: Picture) -> None:
        p.text(8, 24, f"{case['path']}, two sheets", c["muted"], 17)
        p.text(8, 49, f"{case['out_chars']:,} characters reach the model", c["answer"], 20, weight=600)
        shown = [line for line in out[1:] if line][:6]
        for i, line in enumerate(shown):
            p.text(8, 80 + i * 21, line if len(line) <= 56 else line[:55] + "…", c["ink" if line.startswith("##") else "muted"], 13.6, mono=True)

    p.phone(narrow)
    p.save(f"workbook-{theme}.svg")


def crop(name: str, box: tuple[int, int, int, int], size: tuple[int, int] | None = None) -> str:
    """A part of a screenshot as a data URL; with ``size``, as it looks once the whole picture was made that small."""
    from PIL import Image

    picture = Image.open(HERE / f"inputs/{name}.png").convert("RGB")
    if size:
        picture = picture.resize(size, Image.Resampling.LANCZOS).resize(picture.size, Image.Resampling.BICUBIC)
    part = picture.crop(box)
    part = part.resize((920, round(920 * part.height / part.width)), Image.Resampling.BICUBIC)
    out = io.BytesIO()
    part.save(out, "WEBP", quality=82)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def screenshots(theme: str) -> None:
    """Two screenshots of one page: one can be sent smaller, the other cannot."""
    c, sent = THEMES[theme], DATA["retina"]["sent"]
    small = tuple(sent["size"])
    p = Picture(1000, 498, c, f"Two screenshots of the same page. On a high-density display the letters stay sharp when it shrinks, so {sent['tokens']:,} tokens become {sent['out_tokens']:,}. On a large ordinary display they would blur, so that one is sent as it is.")
    # The same two rows of the same table, cut out of both pictures and enlarged.
    shots = (("retina", (1860, 707, 2340, 863)), ("dense", (640, 168, 770, 210)))
    words = {
        "retina": ("Letters stay sharp: sent smaller", f"{sent['tokens']:,} to {sent['out_tokens']:,} tokens", "answer", f"sent at {small[0]:,} × {small[1]}"),
        "dense": ("Letters would blur: left as it is", f"{sent['tokens']:,} tokens, nothing saved", "muted", f"at {small[0]:,} × {small[1]}, not sent"),
    }

    def pair(p: Picture, name: str, box: tuple[int, int, int, int], x: float, y: float, w: float, k: float, taken: bool = True) -> None:
        head, sub, color, below = words[name]
        h = w * (box[3] - box[1]) / (box[2] - box[0])
        p.text(x, y, head, c["ink"], 17 * k, weight=600)
        p.text(x, y + 22 * k, sub, c[color], 15 * k, weight=600 if color == "answer" else 400)
        parts = [("as taken, 2,560 × 1,440, enlarged here", crop(name, box), "muted")] if taken else []
        parts.append((below, crop(name, box, small), "answer" if color == "answer" else "rule"))
        for i, (label, data, tone) in enumerate(parts):
            top = y + 62 * k + i * (h + 40 * k)
            p.text(x, top - 9, label, c[tone], 14 * k)
            p.body.append(f'<clipPath id="{name}{i}{w:g}"><rect x="{x:g}" y="{top:g}" width="{w:g}" height="{h:.1f}" rx="6"/></clipPath><image href="{data}" x="{x:g}" y="{top:g}" width="{w:g}" height="{h:.1f}" clip-path="url(#{name}{i}{w:g})"/>')
            p.body.append(f'<rect x="{x:g}" y="{top:g}" width="{w:g}" height="{h:.1f}" rx="6" fill="none" stroke="{c["edge"] if tone != "rule" else c["rule"]}" stroke-width="1.5"/>')

    for i, (name, box) in enumerate(shots):
        pair(p, name, box, 24 + i * 488, 26, 464, 1)
    p.h = round(26 + 62 + 2 * 464 * 156 / 480 + 40 + 14)
    p.phone(lambda p: [pair(p, name, box, 8 + i * 238, 24, 226, 0.84, taken=False) for i, (name, box) in enumerate(shots)])
    p.save(f"screenshots-{theme}.svg")


def survives(theme: str) -> None:
    """How much of the answer is left: the held-out part of benchmark/filters."""
    c = THEMES[theme]
    results = (HERE.parents[1] / "benchmark/filters/RESULTS.txt").read_text(encoding="utf-8")
    total = [line for line in results.split("\n") if line.startswith("total")][-1]  # the last table is the held-out one
    raw, *sizes = [int(n.replace(",", "")) for n in re.findall(r"\b\d[\d,]*\b(?!%)", total)]
    new, ends, words, old = [int(n) for n in re.findall(r"(\d+)%", total)]
    bars = [
        ("Oracle Vector Agent, version 0.5", new, sizes[0]), ("Version 0.4, without the new filters", old, sizes[3]),
        ("Keep lines that share words with the question", words, sizes[2]), ("Keep the beginning and the end", ends, sizes[1]),
    ]

    def draw(p: Picture, x: float, wide: float, y: float, gap: float, k: float) -> None:
        for i, (name, share, size) in enumerate(bars):
            top, color = y + i * gap, "answer" if i == 0 else "stripe"
            p.text(x, top, name, c["ink"], 15 * k, weight=600 if i == 0 else 400)
            p.rect(x, top + 10, wide, 22, c["panel"], r=3, extra=f'stroke="{c["edge"]}"')
            p.rect(x, top + 10, wide * share / 100, 22, c[color], r=3)
            p.text(x + wide + 14, top + 27, f"{share}%", c["answer" if i == 0 else "ink"], 19 * k, weight=600)
            p.text(x + wide, top, f"in {100 * size / raw:.1f}% of the text", c["muted"], 14 * k, anchor="end")

    p = Picture(1000, 300, c, f"Facts of the answer that are still in the shortened text, on 14 outputs kept aside for the test: {new}% with the filters, {old}% with version 0.4, {words}% when keeping lines that share words with the question, {ends}% when keeping the beginning and the end.")
    p.text(24, 26, "Facts of the answer that the model still reads", c["ink"], 17, weight=600)
    p.text(24, 48, f"14 real outputs that came after the filters were built, {raw / 1e6:.1f} million characters", c["muted"], 15)
    draw(p, 24, 870, 86, 56, 1)

    def narrow(p: Picture) -> None:
        p.text(8, 20, "Facts of the answer that are still there", c["ink"], 18, weight=600)
        short = ("Oracle Vector Agent 0.5", "Version 0.4", "Keep lines with your words", "Keep the beginning and end")
        for i, (name, (_, share, _)) in enumerate(zip(short, bars)):
            top, color = 33 + i * 27, "answer" if i == 0 else "stripe"
            p.rect(8, top, 212 * share / 100, 20, c[color], r=3)
            p.text(8 + 212 * share / 100 + 8, top + 16, f"{share}%", c["answer" if i == 0 else "ink"], 16, weight=600)
            p.text(472, top + 16, name, c["ink" if i == 0 else "muted"], 15.5, weight=600 if i == 0 else 400, anchor="end")

    p.phone(narrow)
    p.save(f"survives-{theme}.svg")


def savings(theme: str) -> None:
    """Time, cost and input of Terminal-Bench 2.0, from benchmark/terminal_bench/summary.json."""
    c = THEMES[theme]
    found = json.loads((HERE.parent.parent / "benchmark/terminal_bench/summary.json").read_text(encoding="utf-8"))

    def clock(seconds: float) -> str:
        minutes = round(seconds / 60)
        return f"{minutes // 60}h {minutes % 60:02d}m"

    def card(title: str, note: str, pair: list[float], show, gap: str, less: str, more: str) -> tuple:
        worse = pair[1] > pair[0]
        return title, note, pair, [show(value) for value in pair], gap, more if worse else less, c["rule" if worse else "db"]

    time, cost, tokens = found["seconds"]["total"], found["cost"]["average"], found["all_input"]["total"]
    cards = [
        card("Wall-clock time", "All runs added up", time, clock, clock(abs(time[1] - time[0])), "faster", "slower"),
        card("Cost per task", "Average of all runs", cost, lambda usd: f"${usd:.4f}", f"{abs(found['cost']['change'])}%", "lower cost", "higher cost"),
        card("Total input tokens", "All runs, new and cached", tokens, lambda n: f"{n / 1e6:.1f}M", f"{abs(tokens[1] - tokens[0]) / 1e6:.1f}M", f"tokens avoided ({abs(found['all_input']['change'])}%)", f"tokens more ({abs(found['all_input']['change'])}%)"),
    ]
    names = ("Without the plugin", "With the plugin")
    said = " ".join(f"{title}: {values[0]} without the plugin, {values[1]} with it, {gap} {word}." for title, _, _, values, gap, word, _ in cards)
    p = Picture(1000, 268, c, f"Terminal-Bench 2.0, {found['tasks']} tasks, {found['runs'][0]} runs without the plugin and {found['runs'][1]} with it. {said}")

    def draw(p: Picture, x: float, y: float, w: float, item: tuple) -> None:
        title, note, pair, values, gap, word, tone = item
        p.rect(x, y, w, 252, c["panel"], r=8, extra=f'stroke="{c["edge"]}"')
        p.text(x + 20, y + 32, title, c["ink"], 17, weight=600)
        p.text(x + 20, y + 53, note, c["muted"], 14)
        for i, (name, amount, value) in enumerate(zip(names, pair, values)):
            top = y + 86 + i * 50
            p.text(x + 20, top, name, c["ink" if i else "muted"], 14)
            p.text(x + w - 20, top, value, c["ink"], 16, weight=600, anchor="end")
            p.rect(x + 20, top + 10, (w - 40) * amount / max(pair), 10, c["db" if i else "stripe"], r=2)
        p.text(x + 20, y + 212, gap, tone, 26, weight=600)
        p.text(x + 20, y + 234, word, tone, 14)

    for i, item in enumerate(cards):
        draw(p, 8 + i * 332, 8, 320, item)

    def narrow(p: Picture) -> None:
        for i, (title, _, _, values, gap, word, tone) in enumerate(cards):
            x = 6 + i * 162
            p.text(x, 18, title, c["ink"], 16, weight=600)
            for y, name, value in zip((42, 62), ("Without", "With"), values):
                p.text(x, y, name, c["muted"], 14)
                p.text(x + 138, y, value, c["ink"], 14, weight=600, anchor="end")
            p.text(x, 96, gap, tone, 24, weight=600)
            p.text(x, 116, word, tone, 14)

    p.phone(narrow)
    p.save(f"savings-{theme}.svg")


def how(theme: str) -> None:
    """The whole idea in one picture: the output goes to Oracle whole and to the model short."""
    c, case = THEMES[theme], DATA["build"]
    source = capture("docker_build_fail")
    hot = lambda line: "rule" if "Error: " in line or "ERROR: " in line or ">>>" in line else ""  # noqa: E731
    p = Picture(1000, 404, c, f"Your agent runs docker build, which prints {case['chars']:,} characters. The plugin stores all of them in Oracle AI Database and gives the model the {case['out_chars']:,} that matter. The model can read any cut line back.")

    def card(x: float, y: float, w: float, h: float, edge: str) -> None:
        p.rect(x, y, w, h, c["panel"], r=10, extra=f'stroke="{c[edge]}" stroke-width="1.5"')

    def arrow(path: str, tip: tuple[float, float], turn: int, color: str) -> None:
        p.body.append(f'<path d="{path}" fill="none" stroke="{c[color]}" stroke-width="2"/><path d="M0 0L-9 -5.5V5.5Z" fill="{c[color]}" transform="translate({tip[0]} {tip[1]}) rotate({turn})"/>')

    y, h = 44, 190
    # The command and everything it prints.
    p.text(24, 26, "Your agent runs a command", c["ink"], 17, weight=600)
    card(24, y, 268, h, "edge")
    p.text(42, y + 30, "$ docker build .", c["ink"], 14, mono=True)
    sheet_of_stripes(p, 42, y + 46, 232, h - 62, source, hot, 130, apart=2.4)
    # The plugin.
    p.text(366, 26, "The plugin picks the lines", c["ink"], 17, weight=600)
    card(366, y, 268, h, "answer")
    for i, (words, color) in enumerate((("Errors stay", "rule"), ("What answers you stays", "answer"), ("Routine is cut and counted", "muted"))):
        p.rect(386, y + 34 + i * 48, 4, 30, c[color], r=2)
        p.text(402, y + 55 + i * 48, words, c["ink"], 16)
    # What the model gets.
    p.text(708, 26, "The model reads the short text", c["ink"], 17, weight=600)
    card(708, y, 268, h, "edge")
    out = case["out"].split("\n")
    kept = [line for line in out if line.strip()]
    for i, line in enumerate(kept):
        p.rect(726, y + 46 + i * 2.5, min(1, len(line) / 130) * 232, 1.6, c["rule" if hot(line) else "db" if line.startswith("…") else "stripe"])
    p.text(726, y + 30, "Step 6 broke, and why", c["ink"], 15)
    p.text(24, y + h + 24, f"{case['chars']:,} characters", c["muted"], 16)
    p.text(708, y + h + 24, f"{case['out_chars']:,} characters", c["answer"], 16, weight=600)
    arrow(f"M298 {y + h / 2}H352", (360, y + h / 2), 0, "muted")
    arrow(f"M640 {y + h / 2}H694", (702, y + h / 2), 0, "answer")
    # The database.
    foot = 322
    card(24, foot, 952, 58, "db")
    p.text(46, foot + 36, "Oracle AI Database", c["db"], 17, weight=600)
    p.text(212, foot + 36, f"keeps the original, all {len(source)} lines, until you delete it", c["ink"], 17)
    arrow(f"M500 {y + h + 6}V{foot - 14}", (500, foot - 6), 90, "db")
    p.text(516, y + h + 50, "stored first", c["db"], 15)
    arrow(f"M900 {foot - 6}V{y + h + 14}", (900, y + h + 6), -90, "db")
    p.text(884, y + h + 50, "read back any line", c["db"], 15, anchor="end")

    def narrow(p: Picture) -> None:
        steps = ((f"docker build prints {case['chars']:,} characters", "ink"), ("Oracle AI Database stores all of them", "db"), (f"The model reads the {case['out_chars']:,} that matter", "answer"), ("Any cut line can be read back", "db"))
        for i, (words, color) in enumerate(steps):
            y = 34 + i * 48
            p.rect(8, y - 21, 4, 32, c[color], r=2)
            p.text(24, y, f"{i + 1}. {words}", c[color], 20, weight=600)

    p.phone(narrow)
    p.save(f"how-{theme}.svg")


def meaning(theme: str) -> None:
    """The question the log example misses, answered by a search that looks at meaning."""
    c = THEMES[theme]
    p = Picture(1000, 264, c, "Asked whether HTTPS is still valid, the small model alone puts a cache warning first. With the search by meaning in front of it, it finds the line that says the certificate was renewed.")
    p.text(24, 34, ">", c["db"], 22, mono=True)
    p.text(50, 34, EXTRAS["question"], c["ink"], 22, mono=True)
    ways = (("words", "The small model alone", "ova spot"), ("meaning", "Search by meaning, then the small model", "ova spot --vector"))

    def side(p: Picture, key: str, x: float, y: float, wide: float, size: float, clip: int, head: str, how: str) -> None:
        found = EXTRAS[key]
        right = "certificate renewed" in found["best"][0][2]
        p.text(x, y, head, c["ink"], 17, weight=600)
        p.text(x, y + 22, f"{how}, {found['seconds']} seconds", c["answer" if right else "muted"], 15, weight=600 if right else 400)
        p.rect(x, y + 36, wide, 112, c["panel"], r=10, extra=f'stroke="{c["answer" if right else "edge"]}" stroke-width="1.5"')
        for i, (_, _, line) in enumerate(found["best"]):
            top = y + 66 + i * 30
            hit = "certificate renewed" in line
            if hit:
                p.rect(x + 8, top - 17, wide - 16, 25, c["answer"], r=4, extra=f'opacity="{c["wash"]}"')
            p.text(x + 18, top, line if len(line) <= clip else line[: clip - 1] + "…", c["answer" if hit else "muted"], size, mono=True)

    for i, (key, head, how) in enumerate(ways):
        side(p, key, 24 + i * 486, 84, 466, 12.6, 57, head, how)
    p.phone(lambda p: [p.text(8, 18, "> " + EXTRAS["question"], c["ink"], 16, mono=True), *(p.text(8, 46 + i * 44, how + ", first of 240", c["muted"], 14) or p.text(8, 66 + i * 44, EXTRAS[key]["best"][0][2].split(" ", 1)[1], c["answer" if key == "meaning" else "muted"], 13.6, mono=True) for i, (key, _, how) in enumerate(ways))])
    p.save(f"meaning-{theme}.svg")


def conversation(theme: str) -> None:
    """A long session, one bar per step: the short steps stay as they are, the long ones become a line."""
    c, talk = THEMES[theme], EXTRAS["conversation"]
    steps, row = talk["steps"], 22
    before, after = talk["tokens_before"], talk["tokens_after"]
    top = 76
    p = Picture(1000, top + len(steps) * row + 8, c, f"A session of {len(steps)} steps and {before:,} tokens becomes {after:,} tokens. {talk['kept']} steps stay word for word, and {talk['compacted']} long outputs become one line each.")
    p.text(24, 26, f"{before:,} tokens of conversation become {after:,}", c["ink"], 17, weight=600)
    p.text(24, 48, f"{talk['kept']} steps stay word for word", c["answer"], 15, weight=600)
    p.text(238, 48, f"{talk['compacted']} long outputs become one line each", c["db"], 15)
    longest = max(step[2] for step in steps)
    for i, (role, name, tokens, fate) in enumerate(steps):
        y = top + i * row
        folded = fate == "compact"
        words = ("> " if role == "user" else "") + (name if len(name) <= 44 else name[:43] + "…")
        p.text(24, y + 13, words, c["ink" if role == "user" else "muted"], 12.6, mono=True)
        w = max(3, 440 * tokens / longest)
        if folded:
            p.rect(392, y + 2, w, 13, c["stripe"], r=2, extra='opacity=".45"')
            p.rect(392, y + 2, 5, 13, c["db"], r=2)
        else:
            p.rect(392, y + 2, w, 13, c["answer"], r=2)
        p.text(392 + w + 10, y + 13, f"{tokens:,}" + (" to one line" if folded else ""), c["db" if folded else "muted"], 13)

    def narrow(p: Picture) -> None:
        p.text(8, 24, f"{before:,} tokens become {after:,}", c["ink"], 20, weight=600)
        p.text(8, 48, f"{talk['kept']} steps stay, {talk['compacted']} long ones become a line", c["muted"], 16)
        for i, (_, name, tokens, _) in enumerate([step for step in steps if step[3] == "compact"]):
            y = 78 + i * 46
            p.text(8, y, name, c["muted"], 15, mono=True)
            p.rect(8, y + 8, 340 * tokens / longest, 14, c["stripe"], r=2, extra='opacity=".45"')
            p.rect(8, y + 8, 5, 14, c["db"], r=2)
            p.text(18 + 340 * tokens / longest, y + 20, f"{tokens:,} tokens", c["db"], 14)

    p.phone(narrow)
    p.save(f"conversation-{theme}.svg")


for name in THEMES:
    how(name)
    closing(name)
    build(name)
    issues(name)
    workbook(name)
    screenshots(name)
    survives(name)
    savings(name)
    one_tool_call(name)
    three_questions(name)
    meaning(name)
    conversation(name)
