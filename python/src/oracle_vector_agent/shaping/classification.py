"""Classify a tool result into a shaping family."""
from __future__ import annotations

import json
import re
from pathlib import PurePath

from .signals import is_log_level, is_timestamped
from .types import ShapeInput

TEST_REPORT = "test_report"
STRUCTURED = "structured"
READ_SOURCE = "read_source"
READ_DOCS = "read_docs"
SEARCH = "search"
DIFF = "diff"
LOG = "log"
TEXT = "text"

TABLE_EXTENSIONS = {".csv": ",", ".tsv": "\t"}
# Captured output: read for its evidence, never edited.
OUTPUT_EXTENSIONS = {".log", ".out", ".err"}
_SOURCE_EXTENSIONS = {
    ".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go",
    ".rs", ".java", ".kt", ".kts", ".c", ".h", ".cc", ".cpp", ".hpp",
    ".cs", ".rb", ".php", ".swift", ".scala", ".lua", ".sql", ".sh",
    ".bash", ".zsh", ".ps1", ".vue", ".svelte",
}
_DOC_EXTENSIONS = {".md", ".mdx", ".rst", ".txt", ".adoc", ".org"}
_SEARCH_TOOLS = {"grep", "find", "glob", "search", "rg", "ripgrep"}

_TEST_COMMAND_RE = re.compile(
    r"(?:^|[\s;&|/(])(?:pytest|py\.test|unittest|tox|nox|vitest|jest|mocha|ctest|rspec|phpunit|"
    r"(?:go|cargo|deno|bun|dotnet|make|mvn|gradlew?|npm|pnpm|yarn)\s+(?:run\s+)?test|node\s+--test)(?=$|[\s:;&|)])",
    re.IGNORECASE,
)
# One of these lines identifies a test runner on its own.
_RUNNER_BANNER_RE = re.compile(
    r"test session starts|short test summary info|^test result: |^Ran \d+ tests? in |"
    r"^\s*Tests?:\s+\d+ \w+|Tests run: \d+|^\d+ examples?, \d+ failures?|^TAP version|"
    r"^=+ .*\d+ (?:passed|failed|error).* =+$|^\s*\d+ (?:passing|failing)\b",
    re.MULTILINE,
)
# Per-test status lines; a few of them together identify a runner.
_TEST_STATUS_RE = re.compile(
    r"^\S+::\S.*\b(?:PASSED|FAILED|ERROR|SKIPPED)\b|^\s*--- (?:PASS|FAIL|SKIP):|^(?:ok|FAIL)\s+\S+\s+[\d.(]|"
    r"^test \S+ \.\.\. |^\s*[✓✔✕✗×]\s|^(?:not )?ok \d+\b|^\d+ (?:passed|failed)\b|^(?:PASS|FAIL)\s+\S+\.\w+",
    re.MULTILINE,
)
_DIFF_RE = re.compile(r"^diff --git |^--- \S.*\n\+\+\+ \S.*\n@@ ", re.MULTILINE)
_READER_RE = re.compile(r"^(?:do\s+|then\s+)?(?:command\s+)?(?:cat|sed|nl|head|tail|bat|less|more)\b")
_SEGMENT_RE = re.compile(r"&&|\|\||[;\n]")
# `sed -n 1,40p`, `head -40`, and `tail -n 40` say which lines they want.
_RANGE_RE = re.compile(r"^(?:command\s+)?(?:sed\s+-n\s+(['\"]?)\d+(?:,\d+)?p\1(?=\s|$)|(?:head|tail)\s+(?:-n\s*|--lines=|-)\d+\b)")
_SILENT_RE = re.compile(r"^(?:(?:cd|echo|printf|for|done)\b.*)?$")
_EXTENSION_RE = re.compile(r"\.[A-Za-z][A-Za-z0-9]*\b")
# For an MCP result, the command is the name of its tool. A search has a path too.
_READS_FILE_RE = re.compile(r"read|get_?file|file_?contents?|view|open|cat(?:_|$)", re.IGNORECASE)
_DECLARED_RE = re.compile(r"^\s*(?:def |class |function |export |func |fn )", re.MULTILINE)
_HEADING_RE = re.compile(r"^#{1,6}\s+\S", re.MULTILINE)


def is_json(text: str) -> bool:
    if not text.lstrip().startswith(("{", "[")):
        return False
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def is_json_lines(lines: list[str]) -> bool:
    """Whether the first lines are one JSON object each."""
    first = [line for line in lines[:8] if line.strip()][:3]
    return len(first) == 3 and all(line.startswith("{") and is_json(line) for line in first)


def read_extension(input_: ShapeInput) -> str | None:
    """Return the extension of the file this call displays.

    ``None`` means the call is not a file read. An empty string is a read of a
    file without a recognizable extension. Shell commands count only when the
    program that prints is itself a file reader: ``python app.py | tail`` shows
    program output, not source.
    """
    if input_.tool == "read":
        return PurePath(input_.path or "").suffix.lower()
    if input_.tool == "mcp" and input_.path and _READS_FILE_RE.search(input_.command or ""):
        # A path without a known extension may be a folder.
        extension = PurePath(input_.path).suffix.lower()
        return extension if extension in _SOURCE_EXTENSIONS | _DOC_EXTENSIONS | TABLE_EXTENSIONS.keys() else None
    if input_.tool != "bash" or not input_.command:
        return None
    for segment in _SEGMENT_RE.split(input_.command):
        reader = segment.split("|", 1)[0].strip()
        if not _READER_RE.match(reader):
            continue
        # `for f in src/*.py; do cat "$f"` names the files outside the reader.
        haystack = input_.command if "$" in reader else reader
        found = [match.group(0).lower() for match in _EXTENSION_RE.finditer(haystack)]
        known = _SOURCE_EXTENSIONS | _DOC_EXTENSIONS | TABLE_EXTENSIONS.keys()
        return next((ext for ext in found if ext in known), found[0] if found else "")
    return None


def asks_for_range(input_: ShapeInput) -> bool:
    """Whether the model named the lines it wants to read.

    A shell command does when all it prints is ranges of source or documents.
    Not of logs: `tail -300 app.log` is a guess at where the evidence is.
    """
    if input_.ranged:
        return True
    if read_extension(input_) not in _SOURCE_EXTENSIONS | _DOC_EXTENSIONS or input_.tool != "bash":
        return False
    for segment in _SEGMENT_RE.split(input_.command or ""):
        stages = [stage.strip().removeprefix("do ").strip() for stage in segment.split("|")]
        if len(stages) == 1 and _SILENT_RE.match(stages[0]):
            continue
        if not all(_READER_RE.match(stage) for stage in stages) or not any(map(_RANGE_RE.match, stages)):
            return False
    return True


def _is_test_report(text: str, command: str) -> bool:
    if _RUNNER_BANNER_RE.search(text):
        return True
    statuses = sum(1 for _ in _TEST_STATUS_RE.finditer(text))
    return statuses >= (1 if _TEST_COMMAND_RE.search(command) else 4)


def _is_log(lines: list[str]) -> bool:
    sample = lines[:300]
    hits = sum(1 for line in sample if is_timestamped(line) or is_log_level(line))
    return len(lines) >= 8 and hits >= 0.35 * len(sample)


def classify_output(input_: ShapeInput, lines: list[str]) -> str:
    """Return the primary shaping family for a tool result."""
    if input_.tool in _SEARCH_TOOLS:
        return SEARCH
    text = "\n".join(lines)
    extension = read_extension(input_)
    if extension in _SOURCE_EXTENSIONS:
        return READ_SOURCE
    if extension in _DOC_EXTENSIONS:
        return READ_DOCS
    if extension in TABLE_EXTENSIONS or is_json(text) or is_json_lines(lines):
        return STRUCTURED
    if input_.tool == "read":
        if _is_log(lines):
            return LOG
        if extension == "" and _HEADING_RE.search(text):
            return READ_DOCS
        if extension == "" and _DECLARED_RE.search(text):
            return READ_SOURCE
        return TEXT
    if _DIFF_RE.search(text):
        return DIFF
    if input_.tool == "mcp" and len(_HEADING_RE.findall(text)) >= 3:
        return READ_DOCS
    if _is_test_report(text, input_.command or ""):
        return TEST_REPORT
    return LOG if _is_log(lines) else TEXT
