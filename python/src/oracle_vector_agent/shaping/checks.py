"""Read which tests or diagnostics failed in the output of a check.

A check is a test run, type check, or lint. Comparing two of them is only honest
when each list of failures is complete, so a parser returns ``None`` unless the
failures it found add up to the count the tool reported. Output cut by ``| tail``
or by a harness then yields no answer instead of a wrong one.
"""
from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field, replace

MAX_FAILURES = 300
MAX_ERROR_CHARS = 240

_SEGMENT_RE = re.compile(r"&&|\|\||[;\n]")
_WRAPPER_RE = re.compile(
    r"^(?:\w+=\S*|env|sudo|time|nice|command|exec|timeout(?:\s+-\S+)*\s+\S+|"
    r"(?:uv|poetry|pdm|pipenv|hatch|rye)\s+run"
    r"(?:\s+--(?:extra|group|with|python|project|directory|package)[ =]\S+|\s+--?[\w-]+)*|"
    r"npx(?:\s+--?\S+)*|bunx|(?:pnpm|yarn)\s+exec|(?:\S*/)?python[\d.]*\s+-m)\s+"
)
_RUNNER_RE = re.compile(
    r"^(?:\S*/)?(?:(?P<tool>pytest|py\.test|unittest|tox|nox|vitest|jest|tsc|vue-tsc|mypy|eslint)|"
    r"ruff\s+check|node\s+(?:--?\S+\s+)*--test|"
    r"(?:cargo|go|deno|bun|npm|pnpm|yarn|make|just)\s+(?:run\s+)?"
    r"(?:test|t|check|lint|vet|build|clippy|typecheck|type-check)(?:[:-][\w:-]+)?)(?=\s|$)"
)
_REDIRECT_RE = re.compile(r"\s*(?:2>&1|&>\s*\S+|\d?>>?\s*\S+)")
_STOPS_EARLY_RE = re.compile(r"(?:^|\s)(?:-x|--exitfirst|--maxfail\S*|--bail\S*|-?-failfast|--fail-fast)(?=\s|=|$)")
# Pytest options that change what is printed, not which tests run.
_DISPLAY_OPTION_RE = re.compile(r"^(?:-[qvsl]+|-r\w+|--tb=\S+|--no-header|--color=\S+|--durations=\S+|-n\S+|-x|--maxfail=\S+)$")


@dataclass(frozen=True)
class Check:
    """A command that runs a check.

    Runs of one ``family`` can be compared. ``targets`` are the test paths the
    command named; an empty one stands for everything.
    """

    family: str
    targets: tuple[str, ...] = ("",)
    tool: str = ""
    # The command shows all the check printed.
    unfiltered: bool = True
    stops_early: bool = False


@dataclass
class CheckRun:
    """Failures by identity, each with its error message."""

    failures: dict[str, str] = field(default_factory=dict)
    # Tests that ran, when the tool says how many.
    total: int | None = None
    # Not everything ran, so a failure that is gone may only not have been reached.
    partial: bool = False


def parse_check(command: str) -> Check | None:
    """Describe the check a shell command runs, or ``None``."""
    where: list[str] = []
    found: list[Check] = []
    for segment in _SEGMENT_RE.split(command):
        text, *pipes = segment.split("|")
        text = text.strip().lstrip("(")
        if re.match(r"cd\s", text):
            where.append(text)
            continue
        while wrapper := _WRAPPER_RE.match(text):
            text = text[wrapper.end() :]
        runner = _RUNNER_RE.match(text)
        if not runner:
            continue
        bare = " ".join(_REDIRECT_RE.sub(" ", text.replace("2>&1", " ")).split())
        family, targets = _pytest_scope(bare) if runner["tool"] in ("pytest", "py.test") else (bare, ("",))
        shown = all(re.match(r"\s*(?:tee|cat)\b", pipe) for pipe in pipes)
        found.append(
            Check(
                family=family,
                targets=targets,
                tool=runner["tool"] or runner.group(0),
                unfiltered=shown and not re.search(r">", text.replace("2>&1", "")),
                stops_early=bool(_STOPS_EARLY_RE.search(bare)),
            )
        )
    if not found:
        return None
    if len(found) == 1:
        return replace(found[0], family=" && ".join([*where, found[0].family]))
    # Failures of several checks in one command cannot be told apart.
    return None


def _pytest_scope(command: str) -> tuple[str, tuple[str, ...]]:
    """Separate the tests a pytest command names from how it runs them."""
    try:
        words = shlex.split(command)[1:]
    except ValueError:
        return command, ("",)
    words = [word for word in words if not _DISPLAY_OPTION_RE.match(word)]
    if any(word.startswith("-") for word in words):
        # An option such as -k or --lf selects tests in ways this cannot see.
        return command, ("",)
    targets = tuple(sorted({re.sub(r"^\./|/$", "", word) for word in words}))
    return "pytest", ("",) if not targets or "." in targets else targets


def covers(targets: tuple[str, ...] | list[str], failure_id: str) -> bool:
    """Whether a run of ``targets`` includes this test."""
    return any(
        not target or failure_id == target or failure_id.startswith((f"{target}/", f"{target}::", f"{target}["))
        for target in targets
    )


def signature(error: str) -> str:
    """The error without what changes between occurrences of the same problem."""
    text = re.sub(r"0x[0-9a-fA-F]+", "0x…", error)
    text = re.sub(r"(?:/[\w.@+-]+){2,}", "<path>", text)
    text = re.sub(r"\d+(?:\.\d+)?", "N", text)
    return re.sub(r"\s+", " ", text).strip().rstrip(".…").lower()


def is_specific(error_signature: str) -> bool:
    """Whether the message alone identifies a problem, whichever test hit it."""
    return len(re.findall(r"[a-z_]{4,}", error_signature)) >= 4


# --- Test runners ---------------------------------------------------------------

Parsed = tuple[list[tuple[str, str]], int, int | None, bool]
"""Failures, the number the tool reported, tests that ran, and whether it stopped early."""


def _next_text(lines: list[str], start: int, skip: str = "") -> str:
    for line in lines[start : start + 8]:
        text = line.strip()
        if text and not (skip and re.match(skip, text)):
            return text
    return ""


_PYTEST_SUMMARY_RE = re.compile(r"^=*\s*(?=\d+ \w)(.*?) in [\d.]+s\b")


def _pytest(lines: list[str], check: Check) -> Parsed | None:
    summaries = [match.group(1) for line in lines if (match := _PYTEST_SUMMARY_RE.match(line))]
    counts: dict[str, int] = {}
    for summary in summaries:
        for number, name in re.findall(r"(\d+) (passed|failed|error|skipped|xfailed|xpassed)", summary):
            counts[name] = counts.get(name, 0) + int(number)
    if not counts:
        return None
    failures = []
    for line in lines:
        match = re.match(r"^(FAILED|ERROR) (\S*(?:\.py|::).*?)(?: - (.*))?$", line)
        if match:
            failures.append((match.group(2).strip(), match.group(3) or ""))
    stopped = any(re.search(r"^!+ .*(?:stopping after|Interrupted)", line) for line in lines)
    return failures, counts.get("failed", 0) + counts.get("error", 0), sum(counts.values()), stopped


def _unittest(lines: list[str], check: Check) -> Parsed | None:
    ran = [int(match.group(1)) for line in lines if (match := re.match(r"^Ran (\d+) tests? in ", line))]
    if not ran:
        return None
    failures = []
    for index, line in enumerate(lines):
        match = re.match(r"^(?:FAIL|ERROR): (.+)$", line)
        if not match:
            continue
        error = ""
        for text in lines[index + 2 :]:
            if text.startswith(("=====", "-----")):
                break
            if re.match(r"^[\w.]*(?:Error|Exception|Exit|Interrupt|Warning)\b", text):
                error = text
        failures.append((match.group(1), error))
    reported = sum(int(n) for line in lines if line.startswith("FAILED (") for n in re.findall(r"(?:failures|errors)=(\d+)", line))
    return failures, reported, sum(ran), False


def _go(lines: list[str], check: Check) -> Parsed | None:
    failures: list[tuple[str, str]] = []
    pending: list[tuple[str, str]] = []
    packages = 0
    for index, line in enumerate(lines):
        if match := re.match(r"^\s*--- FAIL: (\S+)", line):
            message = _next_text(lines, index + 1, r"---|===|FAIL\b")
            pending.append((match.group(1), re.sub(r"^\S+\.go:\d+: ", "", message)))
        elif match := re.match(r"^FAIL\s+(\S+)\s+(?:\[(\w+ failed)\]|[\d.]+s)", line):
            packages += 1
            # A parent test fails with its subtest; the subtest says more.
            leaves = [p for p in pending if not any(other[0].startswith(p[0] + "/") for other in pending)]
            failures += [(f"{match.group(1)}.{name}", error) for name, error in leaves]
            if match.group(2) or not leaves:
                failures.append((match.group(1), match.group(2) or "failed outside a test"))
            pending = []
        elif re.match(r"^ok\s+\S+\s+(?:[\d.]+s|\(cached\))", line):
            packages += 1
    # Go prints no totals, so trust only a list that nothing could have cut.
    if not packages or pending or not check.unfiltered:
        return None
    return failures, len(failures), None, False


def _cargo_test(lines: list[str], check: Check) -> Parsed | None:
    results = [
        (int(match.group(1)), int(match.group(2)))
        for line in lines
        if (match := re.match(r"^test result: \w+\. (\d+) passed; (\d+) failed", line))
    ]
    if not results:
        return None
    errors: dict[str, str] = {}
    for index, line in enumerate(lines):
        if match := re.match(r"^thread '(.+?)'.* panicked at (.*)$", line):
            errors.setdefault(match.group(1), _next_text(lines, index + 1))
    failures = [
        (match.group(1), errors.get(match.group(1), ""))
        for line in lines
        if (match := re.match(r"^test (.+?) \.\.\. FAILED", line))
    ]
    stopped = "--no-fail-fast" not in check.family and any("test failed, to rerun pass" in line for line in lines)
    return failures, sum(failed for _, failed in results), sum(map(sum, results)), stopped


def _jest(lines: list[str], check: Check) -> Parsed | None:
    for line in lines:
        if match := re.match(r"^Tests:\s+(?:(\d+) failed, )?.*?(\d+) total$", line):
            break
    else:
        return None
    failures = {}
    for index, line in enumerate(lines):
        if found := re.match(r"^\s{1,4}● (.+)$", line):
            failures.setdefault(found.group(1).strip(), _next_text(lines, index + 1))
    return list(failures.items()), int(match.group(1) or 0), int(match.group(2)), False


def _vitest(lines: list[str], check: Check) -> Parsed | None:
    for line in lines:
        if match := re.match(r"^\s*Tests\s+(?:(\d+) failed)?.*\((\d+)\)$", line):
            break
    else:
        return None
    failures = {}
    for index, line in enumerate(lines):
        if found := re.match(r"^\s*FAIL\s+(\S.* > .+)$", line):
            failures.setdefault(found.group(1).strip(), _next_text(lines, index + 1, r"FAIL\b"))
    return list(failures.items()), int(match.group(1) or 0), int(match.group(2)), False


def _node(lines: list[str], check: Check) -> Parsed | None:
    counts = {m.group(1): int(m.group(2)) for line in lines if (m := re.match(r"^(?:#|ℹ) (tests|fail) (\d+)$", line))}
    if len(counts) < 2:
        return None
    failures = {}
    start = next((i for i, line in enumerate(lines) if line.startswith("✖ failing tests:")), 0)
    for index, line in enumerate(lines[start + 1 if start else 0 :], start + 1 if start else 0):
        if found := re.match(r"^\s*(?:not ok \d+ - (.+?)|✖ (.+?) \([\d.]+ms\))$", line):
            tap = found.group(1) is not None
            failures.setdefault(found.group(1) or found.group(2), "" if tap else _next_text(lines, index + 1))
    return list(failures.items()), counts["fail"], counts["tests"], False


# --- Diagnostics ----------------------------------------------------------------


def _located(lines: list[str], pattern: str) -> list[tuple[str, str]]:
    """Collect ``file``, ``code``, and ``text`` matches; line numbers would shift."""
    expression = re.compile(pattern)
    found = []
    for line in lines:
        if match := expression.match(line):
            parts = match.groupdict()
            found.append((parts["file"], " ".join(filter(None, (parts.get("code"), parts["text"].strip())))))
    return found


def _count(lines: list[str], pattern: str) -> int | None:
    counts = [int(match.group(1)) for line in lines if (match := re.search(pattern, line))]
    return sum(counts) if counts else None


def _is_silent(lines: list[str]) -> bool:
    """Nothing was printed beyond an npm header or a harness's empty mark."""
    return not any(line.strip() and not re.match(r"^\s*(?:> |\(no output\)|Exit code:? 0\b)", line) for line in lines)


def _tsc(lines: list[str], check: Check) -> Parsed | None:
    problems = _located(lines, r"^(?P<file>\S.*?)(?:\(\d+,\d+\):|:\d+:\d+ -) error (?P<code>TS\d+): (?P<text>.*)$")
    count = _count(lines, r"^Found (\d+) errors?\b")
    if problems and (count is not None or check.unfiltered):
        return problems, len(problems) if count is None else count, None, False
    ran = check.tool in ("tsc", "vue-tsc") or any(re.match(r"^> .*\btsc\b", line) for line in lines)
    return ([], 0, None, False) if ran and check.unfiltered and _is_silent(lines) else None


def _mypy(lines: list[str], check: Check) -> Parsed | None:
    if any(line.startswith("Success: no issues found") for line in lines):
        return [], 0, None, False
    count = _count(lines, r"^Found (\d+) errors? in \d+ files?")
    if count is None:
        return None
    return _located(lines, r"^(?P<file>[^:\s][^:]*):\d+(?::\d+)?: error: (?P<text>.*)$"), count, None, False


def _ruff(lines: list[str], check: Check) -> Parsed | None:
    if any(line.startswith("All checks passed!") for line in lines):
        return [], 0, None, False
    count = _count(lines, r"^Found (\d+) errors?\.$")
    if count is None:
        return None
    problems = _located(lines, r"^(?P<file>[^:\s][^:]*):\d+:\d+: (?P<code>[A-Z]+\d+) (?P<text>.*)$")
    for index, line in enumerate(lines[:-1]):
        rule = re.match(r"^([A-Z]+\d+) (.*)$", line)
        place = re.match(r"^\s*--> (.+?):\d+:\d+$", lines[index + 1])
        if rule and place:
            problems.append((place.group(1), rule.group(0)))
    return problems, count, None, False


def _eslint(lines: list[str], check: Check) -> Parsed | None:
    count = _count(lines, r"^✖ \d+ problems? \((\d+) errors?")
    if count is None:
        clean = check.tool == "eslint" and check.unfiltered and _is_silent(lines)
        return ([], 0, None, False) if clean else None
    problems = []
    file = ""
    for line in lines:
        if match := re.match(r"^\s+\d+:\d+\s+error\s+(.+?)\s*$", line):
            problems.append((file, re.sub(r"\s{2,}", " ", match.group(1))))
        elif re.match(r"^\S.*\.\w+$", line):
            file = line.strip()
    return problems, count, None, False


def _rustc(lines: list[str], check: Check) -> Parsed | None:
    problems = []
    for index, line in enumerate(lines[:-1]):
        error = re.match(r"^error(?:\[E\d+\])?: .*$", line)
        place = re.match(r"^\s*--> (.+?):\d+:\d+$", lines[index + 1])
        if error and place:
            problems.append((place.group(1), error.group(0).removeprefix("error").lstrip(": ")))
    # Cargo writes "due to 1 previous error" and "due to 2 previous errors".
    count = _count(lines, r"^error: could not compile .* due to (\d+) previous error")
    if count is None:
        clean = any(re.match(r"^\s+Finished\b", line) for line in lines)
        return ([], 0, None, False) if clean else None
    # Crates that depend on a broken one were not compiled.
    return problems, count, None, True


def _go_build(lines: list[str], check: Check) -> Parsed | None:
    if not re.search(r"\bgo (?:build|vet)\b", check.tool) or not check.unfiltered:
        return None
    if any("too many errors" in line for line in lines):
        return None
    problems = _located(lines, r"^(?:vet: )?(?:\./)?(?P<file>\S+\.go):\d+:\d+: (?P<text>.*)$")
    return (problems, len(problems), None, False) if problems or _is_silent(lines) else None


_PARSERS: tuple[Callable[[list[str], Check], Parsed | None], ...] = (
    _pytest, _unittest, _cargo_test, _go, _jest, _vitest, _node, _mypy, _ruff, _eslint, _rustc, _tsc, _go_build,
)


def parse_run(lines: list[str], check: Check) -> CheckRun | None:
    """Return every failure of one run, or ``None`` when the list may be incomplete."""
    for parser in _PARSERS:
        parsed = parser(lines, check)
        if parsed is None:
            continue
        found, reported, total, stopped = parsed
        if len(found) != reported or reported > MAX_FAILURES:
            return None
        diagnostics = parser in (_mypy, _ruff, _eslint, _rustc, _tsc, _go_build)
        failures: dict[str, str] = {}
        for name, error in found:
            error = error[:MAX_ERROR_CHARS]
            # A diagnostic has no name of its own: its file and message are one.
            base = f"{name}: {signature(error)}" if diagnostics else name
            key, copy = base, 1
            while key in failures:
                copy += 1
                key = f"{base} #{copy}"
            failures[key] = error
        if any(not covers(check.targets, key) for key in failures):
            return None
        return CheckRun(failures, total, stopped or check.stops_early)
    return None
