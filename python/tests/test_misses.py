"""Which reads show lines that should not have been cut."""
from __future__ import annotations

import pytest

from oracle_vector_agent.misses import RecentCuts
from oracle_vector_agent.shaping.types import ShapeInput

SOURCE = [f"def step_{i}(value):  # part {i} of the plan\n    return value + {i}\n".rstrip() for i in range(100)]
LINES = "\n".join(SOURCE).split("\n")


def read(text, path="src/plan.py"):
    return ShapeInput(tool="read", text=text, path=path)


@pytest.fixture
def cuts():
    recent = RecentCuts()
    recent.add("s", read("\n".join(LINES)), 7, "\n".join(LINES), [(1, 20)])
    return recent


@pytest.mark.parametrize(
    "shown",
    [
        "\n".join(LINES[80:100]),
        "\n".join(f"{n:6d}\t{LINES[n - 1]}" for n in range(81, 101)),
        "[plan.py#0A1B]\n" + "\n".join(f"{n}| {LINES[n - 1]}" for n in range(81, 101)) + "\n\n[Showing lines 81-100]",
    ],
    ids=["bare", "numbered", "with notices"],
)
def test_opening_the_file_again_shows_what_was_missed(cuts, shown):
    assert cuts.reopened("s", read(shown)) == ["local://000007.log:81-100"]
    assert cuts.reopened("s", read(shown)) == [], "the same lines count once"


def test_the_shell_counts_as_well(cuts):
    text = "\n".join(LINES[80:100])
    assert cuts.reopened("s", ShapeInput(tool="bash", text=text, command="cd src && sed -n 81,100p plan.py"))


def test_reads_that_say_nothing_about_the_cut(cuts):
    omitted = "\n".join(LINES[80:100])
    assert cuts.reopened("other", read(omitted)) == [], "another session"
    assert cuts.reopened("s", read(omitted, "src/copy.py")) == [], "another file"
    assert cuts.reopened("s", read("\n".join(LINES[:18]))) == [], "lines that were shown"
    assert cuts.reopened("s", read("\n".join(LINES[40:140]))) == [], "browsing"
    assert cuts.reopened("s", ShapeInput(tool="bash", text=omitted, command="python plan.py")) == [], "not a read"


def test_looking_at_an_edit_is_not_a_miss(cuts):
    edited = [*LINES[80:90], "    raise ValueError(value)", *LINES[91:100]]
    assert cuts.reopened("s", read("\n".join(edited))) == []


def test_a_repeated_line_is_no_evidence():
    recent = RecentCuts()
    text = "\n".join(["first line of the log"] + ["INFO request served by the same worker again"] * 90)
    recent.add("s", read(text, "app.log"), 1, text, [(1, 1)])
    assert recent.reopened("s", read("\n".join(["INFO request served by the same worker again"] * 5), "app.log")) == []
