# /// script
# requires-python = ">=3.11"
# dependencies = ["fonttools[woff]"]
# ///
"""Draw the README's pictures from ``example.json``, each for light and dark pages.

    uv run docs/diagrams/draw.py

Every line, score and count is the engine's own. The fonts (SIL Open Font License)
are cut down to the letters used and stored in the pictures, because an image on
GitHub cannot load anything.
"""
from __future__ import annotations

import base64
import io
import json
import re
from html import escape
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

HERE = Path(__file__).parent
DATA = json.loads((HERE / "example.json").read_text(encoding="utf-8"))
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


def stripes(p: Picture, x: float, top: float, wide: float, pitch: float) -> None:
    """The whole report, one stripe per line, as wide as the line is long."""
    for color, hot in (("stripe", False), ("rule", True)):
        path = ""
        for i, line in enumerate(REPORT):
            failed = " FAILED  " in line
            if line.strip() and hot == (failed or line.startswith("E       Assert")):
                w = round(min(1, len(line) / 80) * wide, 1)
                path += f"M{x} {top + i * pitch:.2f}h{w:g}v{1.7 if failed else pitch * 0.6:.2f}h-{w:g}z"
        p.body.append(f'<path fill="{p.c[color]}" d="{path}"/>')


def closing(theme: str) -> None:
    """The README's first picture: a long test report closes around its failures."""
    c, case = THEMES[theme], DATA["report"]
    out = case["out"].split("\n")
    first = out[: next(i for i, line in enumerate(out) if not line)]  # the list of tests, up to the first blank line
    start = out.index("    def test_split_keeps_every_cent():")
    summary = next(line for line in out if " failed, " in line)
    rows = [*first, "    ⋮", *out[start : start + 4], "    ⋮", summary, out[-1]]
    row, size, top, left, wide, px = 19.6, 12.6, 62, 24, 176, 322
    high = len(rows) * row + 34
    pitch = high / len(REPORT)
    p = Picture(1000, round(top + high + 14), c, f"A test report of {len(REPORT)} lines closes around its nine failures. {case['chars']:,} characters go in, {case['out_chars']:,} reach the model.")
    p.text(left, 26, "What pytest -v prints", c["ink"], 17, weight=600)
    p.text(left, 48, f"{case['chars']:,} characters", c["muted"], 15)
    p.text(px, 26, "What the model reads", c["ink"], 17, weight=600)
    p.text(px, 48, f"{case['out_chars']:,} characters, with all nine failures and their assertions", c["answer"], 15, weight=600)
    p.rect(px, top, 1000 - 24 - px, high, c["panel"], r=10, extra=f'stroke="{c["edge"]}" stroke-width="1.5"')
    line_y = lambda i: top + 30 + i * row  # noqa: E731
    # Where a stretch of the report went: a band from its place on the left to its lines on the right.
    def band(a: int, b: int, i: int, j: int, color: str, strength: float) -> None:
        y0, y1, y2, y3 = top + (a - 1) * pitch, top + b * pitch, line_y(i) - 13.5, line_y(j) + 5.5
        x0, x1 = left + wide + 4, px
        mid = (x0 + x1) / 2
        p.body.append(f'<path d="M{x0} {y0:.1f}C{mid} {y0:.1f} {mid} {y2:.1f} {x1} {y2:.1f}V{y3:.1f}C{mid} {y3:.1f} {mid} {y1:.1f} {x0} {y1:.1f}Z" fill="{color}" opacity="{strength}"/>')
    failed = [n for n, line in enumerate(REPORT, 1) if " FAILED  " in line]
    places = [i for i, line in enumerate(rows) if " FAILED  " in line]
    assert len(failed) == len(places) == 9
    k = 0
    while k < 9:
        j = k
        while j + 1 < 9 and failed[j + 1] == failed[j] + 1:
            j += 1
        band(failed[k], failed[j], places[k], places[j], c["rule"], 0.34)
        k = j + 1
    detail = REPORT.index("    def test_split_keeps_every_cent():") + 1
    band(detail, detail + 3, len(first) + 1, len(first) + 4, c["rule"], 0.34)
    stripes(p, left, top, wide, pitch)
    for i, line in enumerate(rows):
        hot = " FAILED  " in line or line.startswith("E       Assert")
        color = c["rule"] if hot else c["db"] if line.startswith(("…", "Full")) or "⋮" in line else c["ink"] if line is summary else c["muted"]
        p.text(px + 18, line_y(i), line, color, size, mono=True)
    p.phone(closing_phone)
    p.save(f"closing-{theme}.svg")


def closing_phone(p: Picture) -> None:
    c, case = p.c, DATA["report"]
    failed = [(n, line.split("::")[1].split()[0]) for n, line in enumerate(REPORT, 1) if " FAILED  " in line]
    p.text(8, 24, f"{case['chars']:,} characters printed", c["muted"], 17)
    p.text(8, 49, f"{case['out_chars']:,} reach the model", c["answer"], 20, weight=600)
    top, high, wide = 62, 192, 70
    pitch = high / len(REPORT)
    stripes(p, 8, top, wide, pitch)
    for i, (n, name) in enumerate(failed):
        y, at = top + 12 + i * 21.6, top + (n - 0.5) * pitch
        p.body.append(f'<path d="M82 {at:.1f}C100 {at:.1f} 100 {y - 5:.1f} 118 {y - 5:.1f}" stroke="{c["rule"]}" stroke-width="1.2" fill="none" opacity=".6"/>')
        p.text(123, y, name, c["rule"], 14.5, mono=True)


for name in THEMES:
    closing(name)
    one_tool_call(name)
    three_questions(name)
