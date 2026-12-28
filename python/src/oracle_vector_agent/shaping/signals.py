"""Lightweight, deterministic relevance signals used before and after reranking."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
PASS_STATUS_RE = re.compile(
    r"^\s*(?:ok\s+\S|PASS\b|--- PASS|=== (?:RUN|PAUSE|CONT)\b|[✓✔√]\s)|"
    r"\bPASSED\b(?:\s+\[\s*\d+%\])?\s*$|^\S+::\S+ PASSED\b|\.\.\.\s*ok$|^[.s]+(?:\s*\[\s*\d+%\])?$"
)
# Rows of dots and "=== RUN" lines do not stand for one passing test each.
_NOT_ONE_TEST_RE = re.compile(r"^\s*(?:===|[.s]+(?:\s*\[|$))")
STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "can",
    "could", "did", "do", "does", "for", "from", "had", "has", "have", "how",
    "i", "if", "in", "into", "is", "it", "its", "me", "my", "of", "on", "or",
    "our", "please", "should", "so", "tell", "than", "that", "the", "their",
    "them", "then", "there", "this", "to", "was", "we", "were", "what", "when",
    "where", "which", "who", "why", "will", "with", "would", "you", "your",
}
_FAILURE_RE = re.compile(
    r"\b(?:fail(?:ed|ure|ing)?|error|exception|traceback|panic(?:ked)?|assert(?:ion|ed)?|"
    r"denied|unauthori[sz]ed|forbidden|timeout|timed\s*out|not\s+found|unhandled|"
    r"segmentation\s+fault|fatal|critical)\b|[×✗✕]|"
    r"\b(?:status(?:_code)?|http(?:_status)?|code|returned)\s*[:=]?\s*[45]\d\d\b",
    re.IGNORECASE,
)
# `ModuleNotFoundError: No module named 'x'` says why a program ended. In the
# middle of a line, such a name is more often code or prose.
_EXCEPTION_RE = re.compile(r"^\s*(?:Caused by: |Exception in thread|(?:[\w$]+\.)*[A-Z]\w*(?:Error|Exception|Interrupt|Panic)(?:: |:?$))")
_TRACEBACK = "Traceback (most recent call last)"
_WARNING_RE = re.compile(r"\bwarn(?:ing)?s?\b", re.IGNORECASE)
_NO_FAILURE_RE = re.compile(r"\b(?:0|no|without)\s+(?:errors?|failures?|failed|exceptions?|warnings?)\b", re.IGNORECASE)
_DECL_RE = re.compile(
    r"^\s*(?:@|#|//|/\*|def\s|class\s|function\s|export\s|async\s|fn\s|struct\s|"
    r"impl\s|interface\s|enum\s|type\s|const\s|let\s|var\s|public\s|private\s|"
    r"protected\s|CREATE\s+TABLE\b|SELECT\b|INSERT\s+INTO\b|UPDATE\b|DELETE\s+FROM\b)"
)
_LOG_LEVEL_RE = re.compile(r"\b(?:TRACE|DEBUG|INFO|WARN(?:ING)?|ERROR|FATAL|CRITICAL)\b")
_TIMESTAMP_RE = re.compile(r"^\s*(?:\[?\d{4}[-/]\d{2}[-/]\d{2}[T ]|\d{2}:\d{2}:\d{2})")
_PATH_RE = re.compile(r"(?:^|[\s(])(?:[\w.-]+/)+[\w.-]+(?::\d+)?|\.{1,2}/[\w./-]+")
_NOISE_RE = re.compile(
    r"\b(?:PASSED|passed|ok|fine|success(?:ful)?)\b|^\s*(?:#|//)\s*(?:comment|filler)\b",
    re.IGNORECASE,
)


def tokenize(text: str) -> list[str]:
    """Split text into lowercase terms, including snake/camelCase components."""
    terms: list[str] = []
    for raw in _WORD_RE.findall(text or ""):
        for piece in _CAMEL_RE.split(raw):
            for token in re.split(r"_+", piece):
                token = token.lower()
                if token and token not in STOP_WORDS and len(token) > 1:
                    terms.append(token)
    return terms


def extract_words(text: str) -> set[str]:
    """Return the unique lexical terms in *text*."""
    return set(tokenize(text))


def query_terms(query: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for token in tokenize(query):
        if token not in seen:
            seen.add(token)
            out.append(token)
    return out


def failure_strength(line: str) -> float:
    """Return a 0..1 signal for lines that look like actionable failures."""
    line = _NO_FAILURE_RE.sub("", line or "")
    if not line:
        return 0.0
    score = 0.0
    if _EXCEPTION_RE.search(line):
        return 1.0
    if _FAILURE_RE.search(line):
        score = 0.75
    elif _WARNING_RE.search(line):
        score = 0.4
    if re.search(r"\b(?:FAILED|ERROR|FATAL|Traceback|AssertionError|Exception)\b", line):
        score = min(1.0, score + 0.25)
    if line.lstrip().startswith(("E   ", ">   ", "FAILED ", "ERROR ", "Traceback")):
        score = min(1.0, score + 0.15)
    return score


def exception_lines(lines: list[str]) -> set[int]:
    """The line that ends each Python traceback. It names the cause, in words nobody can list."""
    found: set[int] = set()
    for start, line in enumerate(lines):
        column = line.find(_TRACEBACK)
        if column < 0:
            continue
        # A build log puts the same width of step and clock in front of every line.
        for index in range(start + 1, len(lines)):
            text = lines[index][column:]
            if text.strip() and not text.startswith((" ", "\t")):
                found.add(index)
                break
    return found


def structural_prior(lines: list[str], query: str) -> list[float]:
    """Rank lines using lexical overlap, failure cues, and structural evidence."""
    terms = query_terms(query)
    query_text = (query or "").strip().lower()
    out: list[float] = []
    for line in lines:
        text = (line or "").strip()
        if not text:
            out.append(0.0)
            continue
        words = extract_words(text)
        if terms:
            matched = sum(1.0 for term in terms if term in words or term in text.lower())
            coverage = matched / len(terms)
            # Exact long tokens are stronger than a bag-of-words overlap.
            exact = float(any(len(term) >= 5 and term in text.lower() for term in terms))
            lexical = 0.72 * coverage + 0.28 * exact
        else:
            lexical = 0.0
        score = 0.18 + 0.42 * lexical
        score += 0.24 * failure_strength(text)
        if _DECL_RE.search(text):
            score += 0.08
        if _PATH_RE.search(text) or re.search(r"\b\d+:\d+\b", text):
            score += 0.04
        if _LOG_LEVEL_RE.search(text) and not failure_strength(text):
            score += 0.03
        if _NOISE_RE.search(text) and not failure_strength(text):
            score -= 0.08
        if query_text and len(text) >= 8 and query_text in text.lower():
            score += 0.06
        if len(text) < 3:
            score -= 0.12
        if len(text) > 1200:
            score -= 0.04
        out.append(max(0.0, min(1.0, score)))
    return out


def summarize_lines(lines: list[str], gap: Iterable[int], routine: Mapping[int, str]) -> str:
    """Say what kind of lines the gap holds, such as ``1 WARN, 71 INFO``.

    Tells a reader who sees only a gap whether it is worth opening. ``routine``
    names the lines that were recognized as such.
    """
    counts = dict.fromkeys(("error lines", "WARN", "INFO", "DEBUG", "TRACE", "passing"), 0)
    for index in gap:
        line = lines[index]
        if index in routine:
            if label := routine[index]:
                counts[label] = counts.get(label, 0) + 1
        elif PASS_STATUS_RE.search(line):
            counts["passing"] += not _NOT_ONE_TEST_RE.match(line)
        elif failure_strength(line) >= 0.75:
            counts["error lines"] += 1
        elif level := _LOG_LEVEL_RE.search(line):
            name = "WARN" if level.group(0) == "WARNING" else level.group(0)
            counts[name if name in counts else "error lines"] += 1
    return ", ".join(f"{count} {name[:-1] if count == 1 and name.endswith('s') else name}" for name, count in counts.items() if count)


def is_timestamped(line: str) -> bool:
    return bool(_TIMESTAMP_RE.search(line or ""))


def is_log_level(line: str) -> bool:
    return bool(_LOG_LEVEL_RE.search(line or ""))
