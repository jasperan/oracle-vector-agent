"""Write ``data.js`` for the page from ``docs/diagrams/example.json``.

    python3 docs/page/build.py

Each sample becomes the original lines plus what the engine did with them, so the
page can fold and unfold the real thing. Nothing is typed in by hand.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
DIAGRAMS = HERE.parent / "diagrams"
DATA = json.loads((DIAGRAMS / "example.json").read_text(encoding="utf-8"))
SOURCES = {"report": (DIAGRAMS / "pytest.txt").read_text(encoding="utf-8").rstrip("\n").split("\n")}
MARKER = re.compile(r"… \[lines (\d+)-(\d+) omitted(?:: (.*))?\]")


def items(case: dict[str, Any], lines: list[str]) -> list[list[Any]]:
    """What the model reads, in order: kept line numbers, and gaps as [from, to, words]."""
    kept = {n for why in ("rule", "answer", "beside") for n in case[why]}
    out: list[Any] = []
    cursor = 1
    for text in case["out"].split("\n"):
        if text.startswith("Full output:"):
            break
        if found := MARKER.match(text):
            first, last = int(found[1]), int(found[2])
            assert first == cursor, (first, cursor)
            out.append([first, last, found[3] or ""])
            cursor = last + 1
        elif cursor <= len(lines) and lines[cursor - 1] == text:  # chosen, or a gap so short that the line itself is shorter
            out.append(cursor)
            cursor += 1
        else:  # a run of dropped blank lines is shown as one
            assert not text, (cursor, text)
            while cursor <= len(lines) and not lines[cursor - 1].strip() and cursor not in kept:
                cursor += 1
            out.append(0)
    assert {n for n in kept if n <= len(lines)} <= {i for i in out if isinstance(i, int)}
    return out


def sample(name: str) -> dict[str, Any]:
    case = DATA[name]
    lines = SOURCES.get(name, DATA["log"])
    return {key: case[key] for key in ("question", "command", "chars", "out_chars", "rule", "scores")} | {"items": items(case, lines)}


def main() -> None:
    page = {
        "text": {"log": DATA["log"], "report": SOURCES["report"]},
        "samples": {name: sample(name) for name in ("report", "backup", "checkout", "https")},
    }
    answer = next(n for n, line in enumerate(DATA["log"], 1) if "certificate renewed" in line)
    assert answer not in page["samples"]["https"]["items"], "no longer a miss: change what the page says about it"
    page["samples"]["https"]["missed"] = answer
    page["samples"]["report"].pop("scores")  # rules decide a test report; the page does not show scores for it
    (HERE / "data.js").write_text("window.OVA = " + json.dumps(page, ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
    for name, case in page["samples"].items():
        read = sum(isinstance(i, int) and i > 0 for i in case["items"])
        print(f"{name:9} {read} lines read, {sum(isinstance(i, list) for i in case['items'])} gaps")


if __name__ == "__main__":
    main()
