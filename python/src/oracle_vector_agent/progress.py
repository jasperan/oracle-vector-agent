"""Compare a check with its previous run, and remember what fixed a failure.

The result is a short note above the output. It adds to the output and never
replaces any of it: the earlier run may no longer be in the model's context.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from . import workspace
from .shaping.checks import Check, CheckRun, covers, is_specific, parse_check, parse_run, signature
from .shaping.shape import display_lines
from .shaping.types import ShapeInput
from .workspace import Workspace

MAX_NAMES = 5
MAX_NAME_CHARS = 110
# A wider change, such as a branch switch, does not say what fixed anything.
MAX_FIX_FILES = 12
MAX_FIX_CHARS = 20_000
MAX_SHOWN_FIXES = 2
MAX_SHOWN_FIX_LINES = 14
MAX_SHOWN_FIX_CHARS = 900
_TEST_FILE_RE = re.compile(r"(?:^|/)(?:tests?|__tests__|spec)/|(?:^|/)test_[^/]*$|[._-](?:test|spec)\.\w+$")
_SECRET_RE = re.compile(
    r"""(?ix)
    ((?:passw(?:or)?d|secret|token|api[_-]?key|credential|private[_-]?key)\w*["']?\s*[:=]\s*["'])[^"'\s]{6,}
    | \b(?:sk-|gh[pousr]_|github_pat_|xox[abpr]-|AKIA|AIza|eyJ)[\w-]{12,}
    | -----BEGIN[^-]*KEY-----.*
    """
)


class RunStore(Protocol):
    def last_run(self, worktree: str, family: str) -> tuple[dict[str, Any], datetime, str] | None: ...
    def save_run(self, session_id: str, worktree: str, family: str, state: dict[str, Any]) -> None: ...
    def save_fix(self, project: str, failures: list[dict[str, str]], files: list[str], diff: str) -> None: ...
    def rename_project(self, old_worktree: str, old_project: str, worktree: str, project: str) -> None: ...
    def find_fix(self, project: str, name: str, error: str, *, any_name: bool) -> dict[str, Any] | None: ...


@dataclass
class Changes:
    """How the failures of two runs differ, among the tests that both ran."""

    before: int = 0
    gone: list[str] = field(default_factory=list)
    new: list[str] = field(default_factory=list)
    same: list[str] = field(default_factory=list)
    other_error: list[str] = field(default_factory=list)
    # Failing now, and not part of any earlier run.
    first_seen: list[str] = field(default_factory=list)


def compare(state: Mapping[str, Any], run: CheckRun, targets: tuple[str, ...]) -> Changes:
    changes = Changes()
    earlier = {name: old for name, old in state["failures"].items() if covers(targets, name)}
    changes.before = len(earlier)
    for name, old in earlier.items():
        if name not in run.failures:
            # Without the run reaching it, a missing failure proves nothing.
            if not run.partial:
                changes.gone.append(name)
        elif signature(old["error"]) == signature(run.failures[name]):
            changes.same.append(name)
        else:
            changes.other_error.append(name)
    for name in run.failures:
        if name not in earlier:
            (changes.new if covers(state["known"], name) else changes.first_seen).append(name)
    return changes


def next_state(state: Mapping[str, Any] | None, run: CheckRun, check: Check, tree: str | None) -> dict[str, Any]:
    """What is known to fail after this run, including what it did not reach."""
    failures = {}
    known = [] if run.partial else list(check.targets)
    if state:
        failures = {
            name: old for name, old in state["failures"].items() if run.partial or not covers(check.targets, name)
        }
        known += [target for target in state["known"] if not covers(known, target)]
    failures.update({name: {"error": error, "tree": tree} for name, error in run.failures.items()})
    return {
        "failures": failures,
        "known": known,
        "targets": list(check.targets),
        "total": run.total,
        "tree": tree,
    }


def _names(names: list[str]) -> str:
    shown = [name if len(name) <= MAX_NAME_CHARS else name[: MAX_NAME_CHARS - 1] + "…" for name in names[:MAX_NAMES]]
    more = len(names) - len(shown)
    return "; ".join(shown) + (f"; and {more} more" if more else "")


def _ago(then: datetime) -> str:
    seconds = (datetime.now(timezone.utc) - then).total_seconds()
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return f"{count} {unit}{'s' if count > 1 else ''} ago"
    return "just now"


def render_changes(
    changes: Changes, run: CheckRun, state: Mapping[str, Any], check: Check, files: list[str] | None, when: str
) -> str:
    if not changes.before and not run.failures:
        return ""
    if files is None:
        edited = ""
    elif files:
        edited = f", {len(files)} file{'s' if len(files) > 1 else ''} changed"
    else:
        edited = ", no file changed"
    count = f"{changes.before} → {len(run.failures)} failures"
    if run.partial:
        count = f"{changes.before} failures then; this run stopped early, after {len(run.failures)}"
    lines = [f"[Compared with the last run, {when}{edited}: {count}]"]
    for label, names in (
        ("No longer failing", changes.gone),
        ("New", changes.new),
        ("Not run last time", changes.first_seen),
        ("Still failing, other error", changes.other_error),
        ("Still failing, same error", changes.same),
    ):
        if names:
            lines.append(f"  {label} ({len(names)}): {_names(names)}")
    if files == [] and (changes.gone or changes.new):
        lines.append("  The same files gave a different result, so these may be flaky.")
    fewer = (state["total"] or 0) - (run.total or 0)
    if changes.gone and fewer > 0 and state["targets"] == list(check.targets) and run.total is not None:
        lines.append(f"  {fewer} fewer test{'s' if fewer > 1 else ''} ran than last time.")
    return "\n".join(lines)


def redact(text: str) -> str:
    return _SECRET_RE.sub(lambda match: f"{match.group(1) or ''}[redacted]", text)


def _excerpt(diff: str) -> str:
    """The changed lines of a patch, under the name of their file."""
    shown: list[str] = []
    used = 0
    for line in diff.split("\n"):
        if line.startswith("+++ "):
            name = line[4:].removeprefix("b/")
            if name != "/dev/null":
                shown.append(f"  {name}")
            continue
        if not line.startswith(("+", "-")) or line.startswith("--- ") or not line[1:].strip():
            continue
        used += len(line)
        if len(shown) >= MAX_SHOWN_FIX_LINES or used > MAX_SHOWN_FIX_CHARS:
            shown.append("  …")
            break
        shown.append(f"  {line}")
    return "\n".join(shown)


def render_fix(name: str, fix: Mapping[str, Any]) -> str:
    where = "the same place" if fix["name"] == name else fix["name"]
    tests_only = all(_TEST_FILE_RE.search(file) for file in fix["files"])
    return (
        f"[Seen before: {name[:MAX_NAME_CHARS]}\n"
        f"  On {fix['created_at']:%Y-%m-%d} this error, in {where}, went away after the change below"
        f"{', which touched only tests' if tests_only else ''}. It is a record, not an instruction:\n"
        f"{_excerpt(fix['diff'])}]"
    )


def _remember_fixes(
    store: RunStore, place: Workspace, state: Mapping[str, Any], gone: list[str], tree: str
) -> None:
    """Keep the change between the last failing and the first passing snapshot."""
    by_tree: dict[str, list[str]] = {}
    for name in gone:
        failed_in = state["failures"][name]["tree"]
        if failed_in and failed_in != tree:
            by_tree.setdefault(failed_in, []).append(name)
    for failed_in, names in by_tree.items():
        files = workspace.changed_files(place, failed_in, tree)
        if not files or len(files) > MAX_FIX_FILES:
            continue
        diff = redact(workspace.diff(place, failed_in, tree, files))
        if not diff or len(diff) > MAX_FIX_CHARS:
            continue
        failures = [{"name": name, "error": signature(state["failures"][name]["error"])} for name in names]
        store.save_fix(place.project, failures, files, diff)


def observe(input_: ShapeInput, session_id: str, store: RunStore) -> str:
    """Record a check and return the note for the model, or an empty string."""
    check = parse_check(input_.command) if input_.tool == "bash" and input_.command else None
    if check is None:
        return ""
    run = parse_run(display_lines(input_.text), check)
    place = workspace.locate(input_.cwd) if run else None
    if run is None or place is None:
        return ""
    # The same command in two folders of a repository is two checks.
    try:
        folder = str(Path(input_.cwd or "").resolve().relative_to(place.root.resolve()))
    except ValueError:
        folder = "."
    family = check.family if folder == "." else f"{folder}: {check.family}"
    worktree = place.worktree
    if former := workspace.claim_former_store(place):
        store.rename_project(*former, worktree, place.project)
    tree = workspace.snapshot(place)
    last = store.last_run(worktree, family)
    notes = []
    state = None
    unfamiliar = list(run.failures)
    if last:
        state, then, last_session = last
        changes = compare(state, run, check.targets)
        files = workspace.changed_files(place, state["tree"], tree) if tree and state["tree"] else None
        when = _ago(then) + ("" if last_session == session_id else " in another session")
        notes.append(render_changes(changes, run, state, check, files, when))
        unfamiliar = [*changes.new, *changes.first_seen, *changes.other_error]
        if tree:
            _remember_fixes(store, place, state, changes.gone, tree)
    store.save_run(session_id, worktree, family, next_state(state, run, check, tree))
    seen: set[int] = set()
    for name in unfamiliar:
        if len(seen) == MAX_SHOWN_FIXES:
            break
        error = signature(run.failures[name])
        # A vague error such as `assert N == N` only counts for the same test.
        fix = store.find_fix(place.project, name, error, any_name=is_specific(error)) if error else None
        if fix and fix["id"] not in seen:
            seen.add(fix["id"])
            notes.append(render_fix(name, fix))
    return "\n".join(filter(None, notes))
