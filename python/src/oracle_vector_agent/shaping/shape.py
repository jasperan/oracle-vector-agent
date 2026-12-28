"""Tool-result shaping.

Pipeline:
1. pass small results and small or narrowed file reads through verbatim;
2. take the text out of a JSON envelope, and encoded files out of the text;
3. classify the output family, and set routine installer and build lines aside;
4. compute deterministic priorities and ask the ranker about the best lines;
5. select evidence under a char budget that grows with the input;
6. store the original, then render kept lines with omitted-range markers.

Nothing is dropped unless the original was stored first.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping, Set
from dataclasses import replace
from typing import Any

from ..tokens import count_tokens
from .classification import (
    DIFF,
    LOG,
    OUTPUT_EXTENSIONS,
    READ_DOCS,
    READ_SOURCE,
    SEARCH,
    STRUCTURED,
    TABLE_EXTENSIONS,
    TEST_REPORT,
    TEXT,
    asks_for_range,
    classify_output,
    is_json,
    read_extension,
)
from .envelope import hide_marks, split_job_log, strip_blobs, unwrap
from .listing import parse_columns, parse_log, parse_stat
from .notebook import compact_notebook, is_notebook
from .reads import declarations, headings, named_code, outline, strip_line_numbers
from .routine import routine_lines
from .selection import SelectionPolicy, render_selected, select_evidence
from .signals import PASS_STATUS_RE, exception_lines, failure_strength, structural_prior, summarize_lines
from .snapshot import compact_snapshot
from .structured import compact_json, compact_json_lines, compact_table, parse_json_lines, render_table
from .types import CallContext, Scorer, ShapeInput, ShapeOutcome, Sink

# Results below both limits cost more to shape than they save. A long result on
# few lines (minified JSON, one-line logs) is still worth shaping.
MIN_CHARS = 800
MIN_LINES = 20
MIN_CHARS_FEW_LINES = 4000
# A small file read is the agent's primary evidence, and edits need exact text.
READ_PASSTHROUGH_CHARS = 6000
READ_PASSTHROUGH_LINES = 160
# A read the model narrowed itself is already the evidence it asked for.
RANGED_PASSTHROUGH_CHARS = 20_000
TEXT_PASSTHROUGH_CHARS = 2400
MIN_REDUCTION = 0.08
RANKER_CANDIDATES = 40
# The ranker sees a line with this many around it, and the heading or the start
# of the block it is in, looked for at most this far up.
VIEW_RADIUS = 4
PARENT_REACH = 300
# What a line inherits from the score of the line beside it.
NEIGHBOR_SHARE = 0.85

# (floor, ceiling, share of the input) in rendered characters.
_BUDGETS = {
    LOG: (1000, 3000, 0.05),
    SEARCH: (1250, 5000, 0.25),
    DIFF: (1300, 8000, 0.35),
    READ_SOURCE: (1400, 5600, 0.112),
    READ_DOCS: (1250, 4700, 0.112),
    STRUCTURED: (3000, 8000, 0.20),
    "text": (1250, 6000, 0.20),
}
# What is left of an install or a build without its routine lines is short and
# holds the news, so up to this much of it is shown whole and never ranked.
ROUTINE_REST_CHARS = 4000
# A page is what the agent works on: it is shown whole up to this size.
SNAPSHOT_CHARS = 14_000
TEST_BUDGET = 1100
TEST_BUDGET_PER_FAILURE = 450
TEST_BUDGET_MAX = 9000

# How `documents.py` starts the text of a PDF or an Office file: how long it is, and what it lacks.
_ABOUT_RE = re.compile(r"\[.+ as text: .+\]$")
_HEADING_RE = re.compile(r"\s{0,3}#{1,6}\s")
_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_TEST_FAILURE_RE = re.compile(
    r"\bFAILED\b|^\s*FAIL\b|--- FAIL|^not ok\b|^E\s|^>\s|Traceback|\b\w*(?:Error|Exception)\b|"
    r"panicked at|^\s*[×✗✕✘●]\s|^\s*(?:Expected|Received|left|right|want|got)\b\s*[:=]"
)
_TEST_SUMMARY_RE = re.compile(
    r"\b\d+\s+(?:passed|failed|passing|failing|skipped|errors?)\b|^test result:|^\s*Tests?:\s+\d|"
    r"^Ran \d+ tests?|Tests run: \d|\b\d+ examples?, \d+ failures?",
    re.IGNORECASE,
)
_FAILED_COUNT_RE = re.compile(r"(\d+)\s+(?:failed|failing|failures?)\b|\bfailures?[=:]\s*(\d+)", re.IGNORECASE)
# Harnesses report how a command ended in its first or last lines.
_EXIT_STATUS_RE = re.compile(r"\bexit(?:ed)?(?: with)?(?: (?:code|status))?[: ]+-?\d+\b|\btimed out\b", re.IGNORECASE)
_SEARCH_HEADER_RE = re.compile(r"^(?:Binary file|Found |Files matching|\S+/\S+$)")


def display_lines(text: str) -> list[str]:
    """Split into lines as a terminal shows them; line count is unchanged."""
    lines = text.split("\n")
    if "\r" not in text and "\x1b" not in text:
        return lines
    return [_ANSI_RE.sub("", line.rstrip("\r").rsplit("\r", 1)[-1]) for line in lines]


def _budget(kind: str, size: int) -> int:
    floor, ceiling, share = _BUDGETS[kind]
    return max(floor, min(ceiling, int(size * share)))


def _unchanged(input_: ShapeInput) -> ShapeOutcome:
    tokens = count_tokens(input_.text)
    return ShapeOutcome(text=input_.text, in_tokens=tokens, out_tokens=tokens)


def _passes_through(input_: ShapeInput, line_count: int) -> bool:
    size = len(input_.text)
    if size < MIN_CHARS or (line_count < MIN_LINES and size < MIN_CHARS_FEW_LINES):
        return True
    extension = read_extension(input_)
    if extension is None:
        return False
    if size <= RANGED_PASSTHROUGH_CHARS and asks_for_range(input_):
        return True
    if extension in OUTPUT_EXTENSIONS:
        return False
    return size <= READ_PASSTHROUGH_CHARS and line_count <= READ_PASSTHROUGH_LINES


def line_view(lines: list[str], index: int) -> str:
    """What the ranker reads for a line: the line, where it stands, and the ones around it.

    A line such as ``return None`` says little alone. The training script builds
    its examples with this function, so a change here needs a newly trained model.
    """

    def around(part: list[str]) -> str:
        return " ".join(line.strip()[:60] for line in part if line.strip())

    first = max(0, index - VIEW_RADIUS)
    parent = _parent(lines, index)
    place = lines[parent].strip()[:80] if parent is not None and parent < first else ""
    before, after = around(lines[first:index]), around(lines[index + 1 : index + 1 + VIEW_RADIUS])
    return f"{lines[index].strip()[:300]} | {place} | {before} | {after}"


def _parent(lines: list[str], index: int) -> int | None:
    """The heading, or the less indented line, that a line stands under."""
    own = _indent(lines[index])
    for above in range(index - 1, max(-1, index - 1 - PARENT_REACH), -1):
        line = lines[above]
        if line.strip() and (_HEADING_RE.match(line) or _indent(line) < own):
            return above
    return None


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _rank(
    lines: list[str], ctx: CallContext, scorer: Scorer | None, noise: Set[int] = frozenset()
) -> list[float]:
    """Blend structural priorities with ranker scores for the best candidates.

    A view shows the lines around its own as well, so candidates are never
    adjacent: the same number of views then covers up to three times the lines.
    Lines the ranker did not see keep only their structural share, so an
    unscored line can never outrank one the ranker looked at and rejected.
    ``noise`` lines are not worth the ranker's time.
    """
    base = structural_prior(lines, ctx.query)
    if scorer is None or not ctx.query:
        return base
    offered = [i for i in range(len(lines)) if i not in noise and lines[i].strip()]
    candidates: list[int] = []
    covered: set[int] = set()
    for index in sorted(offered, key=lambda i: (-base[i], i)):
        if index not in covered:
            candidates.append(index)
            covered.update((index - 1, index, index + 1))
        if len(candidates) == RANKER_CANDIDATES:
            break
    views = [line_view(lines, i) for i in candidates]
    scores = scorer.score([lines[i] for i in candidates], ctx, views) if candidates else None
    if scores is None or len(scores) != len(candidates):
        return base
    share = [0.0] * len(lines)
    allowed = set(offered)
    for index, score in zip(candidates, scores):
        if math.isfinite(score):
            score = max(0.0, min(1.0, score))
            share[index] = score
            for beside in (index - 1, index + 1):
                if beside in allowed:
                    share[beside] = max(share[beside], NEIGHBOR_SHARE * score)
    return [0.25 * value + 0.75 * extra for value, extra in zip(base, share)]


def _rank_units(ctx: CallContext, scorer: Scorer | None) -> Callable[[list[str]], list[float]]:
    """Rank rows or cells, which stand for themselves: no line around them matters."""

    def rank(texts: list[str]) -> list[float]:
        base = structural_prior(texts, ctx.query)
        if scorer is None or not ctx.query:
            return base
        best = sorted(range(len(texts)), key=lambda i: (-base[i], i))[:RANKER_CANDIDATES]
        views = [f"{' '.join(texts[i].split())[:300]} |  |  | " for i in best]
        scores = scorer.score([texts[i] for i in best], ctx, views)
        if scores is None or len(scores) != len(best):
            return base
        out = [0.25 * value for value in base]
        for index, score in zip(best, scores):
            if math.isfinite(score):
                out[index] += 0.75 * max(0.0, min(1.0, score))
        return out

    return rank


class _Restoring:
    """Stores a text with what was taken out of it before it was shaped."""

    def __init__(self, sink: Sink, restore: Callable[[str], str]):
        self._sink, self._restore = sink, restore
        self.lines = 0

    def save(self, text: str, label: str) -> str:
        self.lines = text.count("\n") + 1
        return self._sink.save(self._restore(text), label)


def _finish(
    input_: ShapeInput,
    body: str,
    step: str,
    sink: Sink | None,
    stats: dict[str, int],
    *,
    original: str | None = None,
    note: str = "",
    kept: list[tuple[int, int]] | None = None,
) -> ShapeOutcome:
    """Store the original and attach its reference, or return it unchanged."""
    source = input_.text if original is None else original
    line_count = source.count("\n") + 1
    footer_room = 80 + len(note)
    if len(body) + footer_room >= len(input_.text) * (1.0 - MIN_REDUCTION):
        return _unchanged(input_)
    ref = None
    if sink is not None:
        base = sink.save(source, f"{input_.tool}:{input_.command or input_.path or ''}")
        ref = f"{base}:1-{line_count}"
        body = f"{body}\nFull output: {ref}{note}"
    return ShapeOutcome(
        text=body,
        steps=[step],
        stats={**stats, "chars_in": len(input_.text), "chars_out": len(body)},
        in_tokens=count_tokens(input_.text),
        out_tokens=count_tokens(body),
        artifact_ref=ref,
        kept=kept or [],
    )


def _runs(selected: list[int]) -> list[tuple[int, int]]:
    """Join sorted line indexes into 1-based ranges."""
    runs: list[tuple[int, int]] = []
    for index in selected:
        if runs and runs[-1][1] == index:
            runs[-1] = (runs[-1][0], index + 1)
        else:
            runs.append((index + 1, index + 1))
    return runs


def _finish_selection(
    input_: ShapeInput,
    lines: list[str],
    selected: list[int],
    step: str,
    sink: Sink | None,
    *,
    first_line: int = 1,
    line_numbers: bool = False,
    routine: Mapping[int, str] | None = None,
    places: list[str] | None = None,
) -> ShapeOutcome:
    note = ""
    if first_line != 1:
        note = f" (line N above is line N{1 - first_line:+d} of it)"
    return _finish(
        input_,
        render_selected(
            lines,
            selected,
            first_line=first_line,
            line_numbers=line_numbers,
            # Source and prose mention errors without reporting any.
            describe=(lambda gap: summarize_lines(lines, gap, routine or {}))
            if step in ("tests", "window", "routine") else None,
            places=places,
        ),
        step,
        sink,
        {"lines_in": len(lines), "lines_out": len(selected)},
        note=note,
        kept=_runs(selected),
    )


def _exit_status(lines: list[str], priorities: list[float]) -> set[int]:
    count = len(lines)
    found = {i for i in (0, 1, *range(max(2, count - 6), count)) if i < count and _EXIT_STATUS_RE.search(lines[i])}
    for index in found:
        priorities[index] = 1.0
    return found


def _select_tests(lines: list[str], priorities: list[float], passing: set[int]) -> list[int]:
    blocked = set(passing)
    mandatory: set[int] = set()
    exit_status = _exit_status(lines, priorities)
    failures = 0
    for index, line in enumerate(lines):
        if index in passing:
            continue
        if _TEST_SUMMARY_RE.search(line):
            mandatory.add(index)
            priorities[index] = 1.0
            for match in _FAILED_COUNT_RE.finditer(line):
                failures = max(failures, int(match.group(1) or match.group(2)))
        elif _TEST_FAILURE_RE.search(line) or failure_strength(line) >= 0.7:
            mandatory.add(index)
            named = line.startswith(("FAILED ", "FAIL ", "not ok ")) or "--- FAIL" in line
            priorities[index] = 0.97 if named else max(priorities[index], 0.85)
    if not mandatory:
        # `go test` prints only "ok <package>" lines when everything passes.
        blocked.clear()
    failures = max(failures, sum(1 for line in lines if line.startswith("FAILED ") or "--- FAIL" in line))
    return select_evidence(
        lines,
        priorities,
        SelectionPolicy(
            budget_chars=min(TEST_BUDGET_MAX, TEST_BUDGET + TEST_BUDGET_PER_FAILURE * failures),
            neighbor_radius=2,
            mandatory=mandatory | exit_status,
            blocked=blocked,
        ),
    )


def _strongest_failures(lines: list[str], priorities: list[float], limit: int) -> set[int]:
    failing = [i for i, line in enumerate(lines) if failure_strength(line) >= 0.7]
    for index in failing:
        priorities[index] = max(priorities[index], 0.9)
    causes = exception_lines(lines)
    for index in causes:
        priorities[index] = 1.0
    return set(sorted({*failing, *causes}, key=lambda i: (-priorities[i], i))[:limit])


def _select_window(
    kind: str, lines: list[str], priorities: list[float], size: int, routine: Set[int] = frozenset()
) -> list[int]:
    policy = SelectionPolicy(budget_chars=_budget(kind if kind in _BUDGETS else "text", size), blocked=set(routine))
    if kind == SEARCH:
        policy.mandatory = {i for i, line in enumerate(lines) if _SEARCH_HEADER_RE.match(line)}
        for index in policy.mandatory:
            priorities[index] = max(priorities[index], 0.7)
        policy.head_lines = 5
    elif kind == DIFF:
        for index, line in enumerate(lines):
            if line.startswith(("diff --git", "+++ ", "@@")):
                policy.mandatory.add(index)
                priorities[index] = max(priorities[index], 0.7)
            elif line.startswith(("+", "-")):
                priorities[index] = max(priorities[index], 0.4)
    elif kind == LOG:
        policy.mandatory = _strongest_failures(lines, priorities, 8)
        policy.neighbor_radius = 2
        policy.tail_lines = 2
    else:
        # Unclassified output: its start says what ran, its end how it went.
        policy.mandatory = _strongest_failures(lines, priorities, 8)
        policy.head_lines = 2
        policy.tail_lines = 3
    policy.mandatory |= _exit_status(lines, priorities)
    return select_evidence(lines, priorities, policy)


def shape_tool_result(
    value: ShapeInput | Mapping[str, Any],
    context: CallContext | None = None,
    scorer: Scorer | None = None,
    sink: Sink | None = None,
) -> ShapeOutcome:
    """Shape one tool result for the active task.

    An outcome without steps carries the original text unchanged. Raises only
    what ``sink.save`` raises; callers then keep the original result.
    """
    input_ = ShapeInput.parse(value)
    ctx = context or CallContext()
    if _passes_through(input_, input_.text.count("\n") + 1):
        return _unchanged(input_)
    if envelope := unwrap(input_):
        whole = _Restoring(sink, lambda text: text + envelope.tail) if sink is not None else None
        outcome = shape_tool_result(envelope.inner, ctx, scorer, whole)
        if not outcome.steps:
            # The same text without its JSON escapes loses nothing.
            return _shorter(input_, envelope.inner.text + envelope.tail, "unwrapped")
        lines = whole.lines if whole else envelope.inner.text.count("\n") + 1
        return _annotate(outcome, envelope.note(lines), lines + envelope.tail.count("\n")) if envelope.note else outcome
    bare, restore = strip_blobs(input_.text)
    if bare != input_.text:
        restoring = _Restoring(sink, restore) if sink is not None else None
        outcome = shape_tool_result(replace(input_, text=bare), ctx, scorer, restoring)
        if not outcome.steps:
            return _finish(input_, hide_marks(bare), "blobs", sink, {})
        outcome.steps.append("blobs")
        outcome.text = hide_marks(outcome.text)
        return outcome
    lines = display_lines(input_.text)
    places = None
    if input_.tool == "bash" and (log := split_job_log(lines)):
        lines, places = log
    first_line = input_.first_line
    shown = lines
    if read_extension(input_) is not None:
        stripped = strip_line_numbers(lines)
        if stripped is not None:
            lines, number = stripped
            # Several files: their own numbers say more than a running count.
            if number is not None:
                shown, first_line = lines, number
    renumber = shown is lines

    kind = classify_output(input_, lines)
    if kind == STRUCTURED:
        text = "\n".join(lines)
        rank = _rank_units(ctx, scorer)
        delimiter = TABLE_EXTENSIONS.get(read_extension(input_) or "")
        budget = _budget(STRUCTURED, len(text))
        original = None
        step = "structured"
        if is_json(text):
            if len(text) > 400 * len(lines):
                # Give minified JSON addressable lines, so ranges can be recalled.
                text = original = _indent_json(text)
            if is_notebook(json.loads(text)):
                step = "notebook"
                compact = compact_notebook(text, None, rank)
            else:
                compact = compact_json(text, budget, ctx.query, rank)
        elif rows := parse_json_lines(lines):
            compact = compact_json_lines(lines, rows, budget, ctx.query, rank)
        else:
            compact = compact_table(text, delimiter, budget, ctx.query, rank) if delimiter else None
        if compact is not None:
            return _finish(input_, compact, step, sink, {"lines_in": len(lines)}, original=original)

    if input_.tool in ("mcp", "bash") and (view := compact_snapshot(lines)):
        return _finish_snapshot(input_, view, ctx, scorer, sink)
    if input_.tool == "bash" and kind in (TEXT, LOG) and (
        listing := parse_log(lines) or parse_stat(lines) or parse_columns(lines)
    ):
        # Whoever asks for thirty commits wants to see thirty.
        budget = max(_budget(STRUCTURED, len(input_.text)), min(_BUDGETS[STRUCTURED][1], 110 * len(listing.rows)))
        table = render_table(listing, budget, ctx.query, _rank_units(ctx, scorer))
        return _finish(input_, table, "listing", sink, {"lines_in": len(lines)})
    size = len(input_.text) if places is None else sum(map(len, lines)) + len(lines)
    # A file or a diff may quote such lines; there they are the content.
    routine: dict[int, str] = {}
    if input_.tool == "bash" and kind in (TEST_REPORT, LOG, TEXT) and read_extension(input_) in (None, *OUTPUT_EXTENSIONS):
        routine = routine_lines(lines, f"{(input_.command or '')[:2000]} {ctx.query}")
    if kind == TEST_REPORT:
        passing = {i for i, line in enumerate(lines) if PASS_STATUS_RE.search(line)} | routine.keys()
        priorities = _rank(lines, ctx, scorer, passing)
        selected = _select_tests(lines, priorities, passing)
        return _finish_selection(input_, lines, selected, "tests", sink, routine=routine, places=places)
    rest = size - sum(len(lines[index]) + 1 for index in routine)
    if routine:
        if rest <= ROUTINE_REST_CHARS:
            news = [index for index in range(len(lines)) if index not in routine]
            outcome = _finish_selection(input_, lines, news, "routine", sink, routine=routine, places=places)
            if outcome.steps:
                return outcome
    if kind not in (READ_SOURCE, READ_DOCS, SEARCH, DIFF, LOG) and size < TEXT_PASSTHROUGH_CHARS:
        return _unchanged(input_)
    # Rank only once the scores are needed: it is a database round trip.
    priorities = _rank(lines, ctx, scorer, routine.keys())
    if kind in (READ_SOURCE, READ_DOCS):
        source = kind == READ_SOURCE
        if marks := declarations(lines) if source else headings(lines):
            # Structural scores alone do not find passages in source code.
            guess = source and not (scorer and ctx.query)
            named = named_code(lines, marks, ctx.query) if source else ()
            selected = outline(lines, marks, _budget(kind, size), None if guess else priorities, named)
            if _ABOUT_RE.match(lines[0]):
                selected = sorted({0, *selected})
            return _finish_selection(
                input_,
                shown,
                selected,
                "outline" if source else "docs",
                sink,
                first_line=first_line,
                line_numbers=renumber,
            )
    return _finish_selection(
        input_,
        shown,
        _select_window(kind, lines, priorities, rest, routine.keys()),
        "routine" if routine else "window",
        sink,
        first_line=first_line,
        line_numbers=input_.tool == "read" and renumber,
        routine=routine,
        places=places,
    )


def _finish_snapshot(
    input_: ShapeInput, view: list[tuple[int, str]], ctx: CallContext, scorer: Scorer | None, sink: Sink | None
) -> ShapeOutcome:
    texts = [text for _, text in view]
    shown: list[int] = list(range(len(view)))
    if sum(map(len, texts)) + len(texts) > SNAPSHOT_CHARS:
        policy = SelectionPolicy(budget_chars=SNAPSHOT_CHARS, head_lines=5, min_priority=0.0)
        shown = select_evidence(texts, _rank(texts, ctx, scorer), policy)
    body: list[str] = []
    cursor = 0
    for position in [*shown, len(view)]:
        if position > cursor:
            # An entry stands for everything up to the next one.
            after = view[position][0] if position < len(view) else input_.text.count("\n") + 1
            body.append(f"… [lines {view[cursor][0] + 1}-{after} omitted]")
        if position < len(view):
            body.append(texts[position])
        cursor = position + 1
    return _finish(input_, "\n".join(body), "snapshot", sink, {"lines_in": input_.text.count("\n") + 1})


def _annotate(outcome: ShapeOutcome, note: str, lines: int) -> ShapeOutcome:
    """Add a line under a shortened text. Its original has ``lines`` lines with what the note is about."""
    if outcome.artifact_ref:
        body, _, rest = outcome.text.rpartition(f"\nFull output: {outcome.artifact_ref}")
        outcome.artifact_ref = re.sub(r"\d+$", str(lines), outcome.artifact_ref)
        outcome.text = f"{body}\n{note}\nFull output: {outcome.artifact_ref}{rest}"
    else:
        outcome.text += f"\n{note}"
    outcome.stats["chars_out"] = len(outcome.text)
    outcome.out_tokens = count_tokens(outcome.text)
    return outcome


def _shorter(input_: ShapeInput, text: str, step: str) -> ShapeOutcome:
    """The same content in fewer characters; nothing to store."""
    if len(text) >= len(input_.text) * (1.0 - MIN_REDUCTION):
        return _unchanged(input_)
    return ShapeOutcome(
        text=text,
        steps=[step],
        stats={"chars_in": len(input_.text), "chars_out": len(text)},
        in_tokens=count_tokens(input_.text),
        out_tokens=count_tokens(text),
    )


def _indent_json(text: str) -> str:
    return json.dumps(json.loads(text), indent=1, ensure_ascii=False)
