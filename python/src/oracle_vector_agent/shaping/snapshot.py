"""Show the accessibility snapshot of a web page without its scaffolding.

Browser MCP servers describe a page as a tree with one node per line. Most nodes
are unnamed boxes. The view keeps every control with the ``ref`` that a click
needs, every text and every link target, and puts a list item or a table row on
one line.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

MIN_NODES = 12
_NODE_RE = re.compile(
    r"""^(?P<indent>\s*)-\ (?P<quote>'?)(?P<role>/?[A-Za-z]+)
        (?:\ (?P<name>"(?:[^"\\]|\\.)*"|/(?:[^/\\]|\\.)+/))?
        (?P<attributes>(?:\ \[[^\]]*\])*)(?P=quote)(?::(?:\ (?P<text>.*))?)?$""",
    re.VERBOSE,
)
_REF_RE = re.compile(r"\[ref=\w+\]")
_STATE_RE = re.compile(r"\[(?:checked|disabled|expanded|selected|pressed|active|level)(?:=\w+)?\]")
# Boxes and wording. A click goes to the control in or around them.
_PASSIVE = {
    "generic", "text", "paragraph", "list", "listitem", "row", "rowgroup", "cell", "gridcell", "group", "none",
    "presentation", "strong", "emphasis", "code", "time", "superscript", "subscript", "separator", "figure", "img",
    "table", "article", "heading", "navigation", "banner", "main", "contentinfo", "region", "complementary",
    "blockquote", "term", "definition", "status", "mark", "deletion", "insertion", "caption", "document",
}
# What reads best on one line with everything in it.
_LINES = {"listitem", "row", "article", "paragraph", "heading"}
_LINE_CHARS = 700
_URL_CHARS = 200
# Wording that every item repeats, such as a hint for screen readers, is shown whole
# this often, and after that by how it starts.
_REPEATS = 2
_REPEATED_CHARS = 20


@dataclass
class _Node:
    index: int
    role: str
    name: str = ""
    text: str = ""
    ref: str = ""
    state: str = ""
    url: str = ""
    clickable: bool = False
    children: list[_Node] = field(default_factory=list)


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    return text.replace('\\"', '"').replace("''", "'")


def _parse(lines: list[str]) -> tuple[_Node, int, int] | None:
    """Return the tree, and the first and last line that belong to it."""
    root = _Node(-1, "root")
    stack: list[tuple[int, _Node]] = [(-1, root)]
    first = last = -1
    for index, line in enumerate(lines):
        match = _NODE_RE.match(line)
        if not match or (first < 0 and "[ref=" not in line):
            if first >= 0 and line.strip() and not line.startswith(" "):
                break
            if first >= 0 and line.strip():
                return None
            continue
        if first < 0:
            first = index
        last = index
        indent = len(match["indent"])
        while stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        if match["role"].startswith("/"):
            if match["role"] == "/url":
                parent.url = _unquote(match["text"] or "")
            continue
        attributes = match["attributes"] or ""
        ref = _REF_RE.search(attributes)
        node = _Node(
            index, match["role"], _unquote(match["name"] or ""), _unquote(match["text"] or ""),
            ref.group(0) if ref else "",
            " ".join(m.group(0) for m in _STATE_RE.finditer(attributes) if not m.group(0).startswith("[level")),
            clickable="[cursor=pointer]" in attributes,
        )
        parent.children.append(node)
        stack.append((indent, node))
    return (root, first, last) if first >= 0 else None


def _says(node: _Node) -> str:
    """The words of a node and everything in it."""
    return " ".join(filter(None, [node.name, node.text, *map(_says, node.children)]))


def _label(node: _Node, inside: bool) -> str:
    """The node itself, or nothing when it is only a box. ``inside`` a control, wording needs no ref."""
    words = node.name or node.text
    control = node.role not in _PASSIVE or (node.clickable and not inside)
    if not control:
        if node.role == "heading" and words:
            return f"# {words}"
        if node.role == "img" and words:
            return f"[{words}]"
        return "" if re.fullmatch(r"\W*", words) else words
    if not words:
        words = " ".join(_says(node).split())
    if node.name and node.text and node.text != node.name:
        words = f"{node.name}: {node.text}"
    url = node.url if len(node.url) <= _URL_CHARS else f"{node.url[:_URL_CHARS]}…"
    return " ".join(filter(None, [node.role, f'"{words}"' if words else "", node.ref, node.state, url]))


def _pieces(node: _Node, inside: bool = False, said: str = "") -> list[tuple[int, str]]:
    label = _label(node, inside)
    control = bool(label) and node.ref in label and bool(node.ref)
    if label and not control and label.strip("#[] ") in said:
        label = ""  # The control around it has said so.
    out = [(node.index, label)] if label else []
    said = f"{said} {label}" if control else said
    for child in node.children:
        out += _pieces(child, inside or control, said)
    return out


def _write(node: _Node, depth: int, out: list[tuple[int, str]]) -> None:
    if node.role in _LINES and not any(_has_lines(child) for child in node.children):
        pieces = _pieces(node)
        joined = " · ".join(text for _, text in pieces)
        if len(joined) <= _LINE_CHARS:
            if joined:
                out.append((node.index, " " * depth + joined))
            return
    label = _label(node, False)
    if label:
        out.append((node.index, " " * depth + label))
    if label and node.ref and node.ref in label:
        said = label
        for child in node.children:
            out += [(i, " " * (depth + 1) + text) for i, text in _pieces(child, True, said)]
        return
    for child in node.children:
        _write(child, depth + bool(label), out)


def _has_lines(node: _Node) -> bool:
    return node.role in ("listitem", "row", "article") or any(map(_has_lines, node.children))


def compact_snapshot(lines: list[str]) -> list[tuple[int, str]] | None:
    """Return the lines of the view, each with the index of the line it stands for."""
    if sum(1 for line in lines[:400] if "[ref=" in line and line.lstrip().startswith("- ")) < MIN_NODES:
        return None
    parsed = _parse(lines)
    if parsed is None:
        return None
    root, first, last = parsed
    _drop_repeats(root)
    out = [(i, line) for i, line in enumerate(lines[:first])]
    for child in root.children:
        _write(child, 0, out)
    return out + [(i, lines[i]) for i in range(last + 1, len(lines))]


def _drop_repeats(root: _Node) -> None:
    def walk(node: _Node) -> Iterator[_Node]:
        yield node
        for child in node.children:
            yield from walk(child)

    nodes = list(walk(root))
    # Two names that start alike have to stay apart: `Deployment to production failed`.
    alike: dict[str, set[str]] = {}
    for node in nodes:
        alike.setdefault(node.name.strip(" ·•|")[:_REPEATED_CHARS], set()).add(node.name.strip(" ·•|"))
    seen: Counter[str] = Counter()
    for node in nodes:
        node.name, node.text = node.name.strip(" ·•|"), node.text.strip(" ·•|")
        # Short words may be data: a column of "open" has to stay a column.
        if node.role in _PASSIVE and not node.clickable and len(node.name) > _REPEATED_CHARS:
            seen[node.name] += 1
            if seen[node.name] > _REPEATS and len(alike[node.name[:_REPEATED_CHARS]]) == 1:
                node.name = f"{node.name[:_REPEATED_CHARS].rstrip()}…"
