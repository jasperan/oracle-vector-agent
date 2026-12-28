"""Shaping engine tests that need no database."""
from __future__ import annotations

import json
import re

import pytest

from oracle_vector_agent.shaping.classification import (
    DIFF,
    LOG,
    READ_DOCS,
    READ_SOURCE,
    SEARCH,
    STRUCTURED,
    TEST_REPORT,
    TEXT,
    classify_output,
)
from oracle_vector_agent.shaping.selection import SelectionPolicy, render_selected, select_evidence
from oracle_vector_agent.shaping.shape import shape_tool_result
from oracle_vector_agent.shaping.signals import failure_strength
from oracle_vector_agent.shaping.types import CallContext, ShapeInput
from oracle_vector_agent.text import artifact_ref, parse_artifact_ref


class Sink:
    def __init__(self) -> None:
        self.saved: list[str] = []

    def save(self, text: str, label: str) -> str:
        self.saved.append(text)
        return artifact_ref(len(self.saved))


class BrokenSink:
    def save(self, text: str, label: str) -> str:
        raise RuntimeError("database down")


def shape(text, *, intent="fix the bug", scorer=None, sink=None, **fields):
    return shape_tool_result(ShapeInput(text=text, **fields), CallContext(intent=intent), scorer, sink or Sink())


def pytest_run(*failure_lines: str) -> str:
    return "\n".join(
        [
            "============================= test session starts ==============================",
            *(f"tests/a.py::test_{i} PASSED          [ 86%]" for i in range(400, 480)),
            "=================================== FAILURES ===================================",
            *failure_lines,
            "========================= 80 passed, 1 failed in 0.5s ==========================",
        ]
    )


def log_with_error() -> str:
    lines = [f"2026-12-22 INFO worker {i} processed batch {i % 5}" for i in range(120)]
    lines[73] = "2026-12-22 ERROR token refresh failed: 401 unauthorized"
    return "\n".join(lines)


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        (TEST_REPORT, {"tool": "bash", "command": "pytest -q", "text": pytest_run("E  assert 1 == 2")}),
        (LOG, {"tool": "bash", "command": "cat app.log", "text": log_with_error()}),
        (STRUCTURED, {"tool": "bash", "command": "cat rows.json", "text": json.dumps([{"id": i} for i in range(8)])}),
        (READ_SOURCE, {"tool": "read", "path": "a.ts", "text": "function a() {}"}),
        (READ_DOCS, {"tool": "read", "path": "README.md", "text": "# Hi\nbody"}),
        (SEARCH, {"tool": "grep", "text": "a.ts:1:hello"}),
        (DIFF, {"tool": "bash", "text": "diff --git a b\n+++ b\n@@ -1 +1 @@"}),
        (TEXT, {"tool": "bash", "text": "plain output"}),
        (READ_SOURCE, {"tool": "bash", "command": 'for f in app/*.py; do cat -n "$f"; done', "text": "x = 1\n" * 30}),
    ],
)
def test_classification(kind, fields):
    assert classify_output(ShapeInput(**fields), fields["text"].split("\n")) == kind


def test_running_a_program_is_not_a_source_read():
    lines = ["output"] * 50
    input_ = ShapeInput(tool="bash", command="python app.py | tail -100", text="\n".join(lines))
    assert classify_output(input_, lines) != READ_SOURCE


def test_selection_respects_budget_mandatory_and_blocked_lines():
    lines = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta"]
    selected = select_evidence(
        lines,
        [0.1, 0.2, 0.95, 0.1, 0.1, 0.9, 0.1],
        SelectionPolicy(budget_chars=18, neighbor_radius=1, mandatory={3}, blocked={1}, min_priority=0.25),
    )
    assert {2, 3} <= set(selected) and 1 not in selected
    assert sum(len(lines[i]) for i in selected) <= 18


def test_test_report_keeps_the_failure_and_drops_passes():
    text = pytest_run("E       assert 200 == 401", "FAILED tests/test_auth.py::test_expired - assert 200 == 401")
    out = shape(text, tool="bash", command="pytest -q")
    assert out.steps == ["tests"]
    assert "FAILED tests/test_auth.py::test_expired" in out.text
    assert "80 passed, 1 failed" in out.text
    assert "test_440 PASSED" not in out.text
    assert out.artifact_ref == f"local://000001.log:1-{text.count(chr(10)) + 1}"


@pytest.mark.parametrize("status", ["Command exited with code 1", "Exit code: 137", "Command timed out after 120s"])
@pytest.mark.parametrize("text", [pytest_run("E   assert 1 == 2"), log_with_error()], ids=["tests", "log"])
def test_exit_status_always_survives(text, status):
    assert status in shape(f"{text}\n\n{status}", tool="bash", command="make").text
    assert status in shape(f"{status}\n{text}", tool="bash", command="make").text


def test_a_single_short_line_is_not_replaced_by_a_marker():
    assert render_selected(["a", "short", "b"], [0, 2]) == "a\nshort\nb"
    assert render_selected(["a", "x", "y", "b"], [0, 3]) == "a\n… [lines 2-3 omitted]\nb"


def test_failure_lines_that_mention_ok_survive():
    text = pytest_run("E       AssertionError: assert 'ok' == 'failed'", "FAILED tests/a.py::test_success - assert 'ok'")
    out = shape(text, tool="bash", command="pytest")
    assert "assert 'ok' == 'failed'" in out.text
    assert "FAILED tests/a.py::test_success" in out.text


def test_passing_test_names_with_numbers_are_not_failures():
    assert failure_strength("tests/test_bulk.py::test_case[404] PASSED          [ 86%]") == 0.0


def test_all_passing_run_keeps_its_summary():
    lines = [f"tests/test_bulk.py::test_case[{i}] PASSED          [ 86%]" for i in range(100)]
    out = shape("\n".join([*lines, "===== 100 passed in 0.04s ====="]), tool="bash", command="./run-tests")
    assert "100 passed in 0.04s" in out.text
    assert "PASSED" not in out.text


def test_log_keeps_the_error():
    text = log_with_error()
    out = shape(text, tool="bash", command="cat app.log", intent="why did token refresh fail")
    assert out.steps == ["window"]
    assert "401 unauthorized" in out.text
    assert len(out.text) < len(text) * 0.25


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("package.json", json.dumps({"scripts": {f"s{i}": "echo hello world" for i in range(30)}}, indent=2)),
        ("config.yaml", "\n".join(f"key_{i}: value number {i}" for i in range(60))),
        ("auth.py", "def auth_check(token):\n    return token == 'valid'\n" * 25),
    ],
)
def test_small_file_reads_are_verbatim(path, text):
    out = shape(text, tool="read", path=path)
    assert out.text == text and out.steps == []


@pytest.mark.parametrize(
    ("command", "whole"),
    [
        ("sed -n '1,120p' a.py && echo === && sed -n '1,120p' b.py", True),
        ("command sed -n 1,120p a.py", True),
        ("cd src && cat a.py | head -120 && head -n 120 b.py", True),
        ("for f in a.py b.py; do echo $f; sed -n 1,120p $f; done", True),
        ("cat a.py b.py", False),
        ("sed -n '1,120p' a.py && cat b.py", False),
        ("sed -n '1,120p' a.py | sort", False),
        ("tail -240 app.log", False),
    ],
)
def test_ranges_asked_for_in_the_shell_are_verbatim(command, whole):
    text = "\n".join(f"def helper_{i}(value):\n    return value * {i} + offset_{i}" for i in range(240))
    assert (shape(text, tool="bash", command=command).steps == []) is whole


def test_several_numbered_files_keep_their_declarations():
    files = [
        [f"def {name}_{i}(value):\n    total = value * {i}\n    total += {i}\n    return total\n" for i in range(12)]
        for name in ("alpha", "beta", "gamma")
    ]
    text = ""
    for number, functions in enumerate(files):
        body = "\n".join(functions).split("\n")
        text += f"==== {number}.py\n" + "".join(f"{i:6d}\t{line}\n" for i, line in enumerate(body, 1))
    out = shape(text, tool="bash", command='for f in *.py; do echo "==== $f"; cat -n "$f"; done')
    assert out.steps == ["outline"]
    for name in ("alpha", "beta", "gamma"):
        assert f"     1\tdef {name}_0(value):" in out.text.split("\n")
        assert f"def {name}_11(value):" in out.text


def test_ranged_reads_are_verbatim():
    text = "\n".join(f"def f_{i}(): return {i}" for i in range(400))
    assert shape(text, tool="read", path="big.py", ranged=True, first_line=900).steps == []
    assert shape(text, tool="read", path="big.py").steps == ["outline"]


def test_numbered_reads_keep_source_line_numbers():
    text = "\n".join(f"{i + 101}\tdef helper_{i}(value): return value * {i}" for i in range(400))
    out = shape(text, tool="read", path="big.py", first_line=101, intent="what does helper_7 do")
    assert out.steps == ["outline"]
    assert any(line.lstrip().startswith("108") and "helper_7" in line for line in out.text.split("\n"))


def test_nothing_is_dropped_when_the_original_cannot_be_stored():
    with pytest.raises(RuntimeError):
        shape(log_with_error(), tool="bash", command="cat app.log", sink=BrokenSink())


def test_git_status_keeps_its_file_list():
    text = "On branch main\nChanges not staged:\n" + "\n".join(f"\tmodified:   lib/mod_{i}/w_{i}.txt" for i in range(40))
    out = shape(text, tool="bash", command="git status")
    assert all(f"lib/mod_{i}/" in out.text for i in range(40))


def test_minified_json_is_shaped_with_addressable_lines():
    sink = Sink()
    text = json.dumps([{"id": i, "v": "y" * 20} for i in range(2000)])
    out = shape(text, tool="bash", command="curl api", sink=sink)
    assert out.steps == ["structured"]
    assert out.out_tokens < out.in_tokens * 0.1
    assert sink.saved[0].count("\n") > 2000 and json.loads(sink.saved[0]) == json.loads(text)


def test_json_keeps_sibling_fields_and_failing_rows():
    rows = [{"id": i, "state": "connection error" if i == 50 else "fine"} for i in range(100)]
    out = shape(json.dumps({"error": "quota exceeded", "rows": rows}, indent=1), tool="bash", command="curl api")
    assert "quota exceeded" in out.text and "connection error" in out.text


def test_json_shows_a_field_that_only_a_late_row_has():
    rows = [{"id": i, "status": "paid"} for i in range(80)]
    rows[53] = {"id": 53, "status": "failed", "error": "card expired"}
    out = shape(json.dumps(rows, indent=1), tool="bash", command="curl api", intent="Which order failed?")
    assert "id|status|error" in out.text
    assert "53|failed|card expired" in out.text


def test_json_names_or_counts_the_columns_that_do_not_fit():
    rows = [{f"c{n}": f"{i * (n + 1)} {'x' * n * 4}" for n in range(33)} for i in range(80)]
    out = shape(json.dumps(rows, indent=1), tool="bash", command="curl api")
    header = out.text.split("\n")[0]
    shown = set(re.findall(r"\bc\d+\b", header))
    named = out.text.split("More columns: ")[1].split("\n")[0]
    more = int(re.search(r"and (\d+) more$", named)[1])
    assert shown and len(shown) + len(re.findall(r"\bc\d+\b", named)) + more == 33


def test_ranker_rejected_lines_lose_to_ranked_ones():
    lines = [f"note {i} about something ordinary here" for i in range(200)]
    lines[120] = "the retry budget is seven attempts"

    class Scorer:
        def score(self, items, ctx, views=None):
            return [0.99 if "retry budget" in item else 0.01 for item in items]

    out = shape("\n".join(lines), tool="bash", command="./notes", intent="retry budget", scorer=Scorer())
    assert "retry budget is seven" in out.text


def test_docs_read_keeps_relevant_section():
    text = "\n".join(
        ["# Guide", "", "## Installation", *["Install the client package on every host you use."] * 120]
        + ["", "## Token rotation", *["Rotate API tokens before they expire each month."] * 120]
    )
    out = shape(text, tool="read", path="guide.md", intent="how do API tokens rotate")
    assert out.steps == ["docs"]
    assert "## Installation" in out.text and "Rotate API tokens" in out.text


class RanksHigh:
    """Finds the lines that contain ``needle``."""

    def __init__(self, needle):
        self.needle = needle

    def score(self, items, ctx, views=None):
        return [0.99 if self.needle in item else 0.01 for item in items]


def test_docs_show_a_passage_under_its_heading_from_any_section():
    sections = [f"## Part {i}\n" + "\n".join(f"Filler sentence {i}.{j} about things." for j in range(20)) for i in range(12)]
    for i in (1, 4, 6, 9, 11):
        sections[i] += f"\nThe zebra rule number {i} applies here."
    out = shape("\n".join(sections), scorer=RanksHigh("zebra"), tool="read", path="RULES.md", intent="zebra rules")
    assert out.steps == ["docs"]
    for i in (1, 4, 6, 9, 11):
        assert f"zebra rule number {i} " in out.text and f"## Part {i}\n" in out.text


def test_a_named_function_leaves_room_for_what_the_ranker_found():
    body = "\n".join(f"    value_{i} = compute_something_long({i}, 'padding text here')" for i in range(58))
    others = "\n".join(f"def helper_{i}(x):\n    return x + {i}\n" for i in range(60))
    text = f"def load_settings(path):\n{body}\n\n{others}\ndef other():\n    raise ZebraError('wrong stripe')\n"
    out = shape(text, scorer=RanksHigh("Zebra"), tool="read", path="a.py", intent="why does load_settings raise ZebraError")
    assert "def load_settings(path):" in out.text and "value_0 " in out.text
    assert "ZebraError" in out.text and "def other():" in out.text


def test_unicode_line_separators_do_not_shift_line_numbers():
    lines = [f"2026-12-22 INFO row {i} \u2028 payload\x0c {i}" for i in range(100)]
    lines[60] = "2026-12-22 ERROR checkout failed"
    out = shape("\n".join(lines), tool="bash", command="cat app.log")
    assert out.artifact_ref.endswith(":1-100")


def test_artifact_refs():
    assert artifact_ref(101) == "local://000101.log"
    assert parse_artifact_ref("local://000101.log:9-80") == (101, 9, 80)
    assert parse_artifact_ref("local://1234567.log") == (1234567, None, None)
    with pytest.raises(ValueError):
        parse_artifact_ref("local://../etc/passwd")
