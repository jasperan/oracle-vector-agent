"""Read PDF and Office files as text.

Agents that open such a file get bytes, an error, or a picture of every page.
The text is a fraction of that. Pages, slides, and sheets become headings, so
the engine can show a long document as a map with the relevant passages.
"""
from __future__ import annotations

import logging
import re
import shlex
import time
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree

from .shaping.types import ShapeInput

logger = logging.getLogger(__name__)

NOTEBOOK = ".ipynb"
EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx", NOTEBOOK}
MAX_BYTES = 60_000_000
# A hook waits for the answer, so a long file is read as far as this allows.
MAX_SECONDS = 8.0
# XML of a small archive can unpack to gigabytes.
MAX_PART_BYTES = 200_000_000
MAX_SHEET_ROWS = 5000
MAX_CHARS = 1_000_000
# Scanned pages have next to no text; only the picture helps there.
_MIN_CHARS_PER_PAGE = 40
_PRINTERS = {"cat", "head", "tail", "less", "more", "bat", "strings"}

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _document_path(input_: ShapeInput) -> Path | None:
    """The document that this call tried to show."""
    name = input_.path
    if input_.tool == "bash":
        try:
            words = shlex.split(input_.command or "")
        except ValueError:
            return None
        # Only a command that prints this one file; its output is replaced.
        if len(words) < 2 or words[0] not in _PRINTERS:
            return None
        name = words[-1]
    elif input_.tool != "read":
        return None
    if not name or Path(name).suffix.lower() not in EXTENSIONS:
        return None
    path = Path(name).expanduser()
    return path if path.is_absolute() else Path(input_.cwd or ".") / path


def _is_readable(text: str) -> bool:
    """Whether the harness showed text already, as some do."""
    sample = text[:4000]
    if not sample.strip() or sample.lstrip().startswith(("%PDF-", "PK\x03\x04")):
        return False
    odd = sum(1 for char in sample if char == "\ufffd" or (ord(char) < 32 and char not in "\t\n\r\f"))
    return odd < 0.02 * len(sample)


def open_document(input_: ShapeInput) -> ShapeInput | None:
    """Return the call with the text of its document, or ``None`` to leave it alone."""
    path = _document_path(input_)
    if path is None or input_.ranged or _is_readable(input_.text):
        return None
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        if path.suffix.lower() == NOTEBOOK:
            # Text already; some harnesses show it in a form of their own.
            return replace(input_, tool="read", text=path.read_text(encoding="utf-8"), path=str(path), command=None)
        text = extract(path)
    except Exception:
        # Damaged, encrypted, or not what its name says: the harness's result stays.
        logger.warning("could not read %s as text", path.suffix, exc_info=True)
        return None
    # The added extension tells the engine to look for headings.
    return replace(input_, tool="read", text=text, path=f"{path}.md", command=None) if text else None


def extract(path: Path) -> str | None:
    """The text of a document, or ``None`` when it has none to speak of."""
    kind = path.suffix.lower()
    if kind == ".pdf":
        return _pdf(path)
    with zipfile.ZipFile(path) as archive:
        if any(info.file_size > MAX_PART_BYTES for info in archive.infolist() if info.filename.endswith(".xml")):
            return None
        reader = {".docx": _docx, ".pptx": _pptx, ".xlsx": _xlsx}[kind]
        about, parts = reader(archive)
    body = "\n".join(parts).strip()
    if len(body) > MAX_CHARS:
        body = body[:MAX_CHARS]
        about += f", of which the first {MAX_CHARS:,} characters are here"
    return f"[{path.name} as text: {about}]\n{body}" if body else None


def _pdf(path: Path) -> str | None:
    from pypdf import PdfReader

    started = time.monotonic()
    reader = PdfReader(path)
    count = len(reader.pages)
    titles = _pdf_titles(reader)
    parts: list[str] = []
    done = chars = 0
    for number, page in enumerate(reader.pages, 1):
        if time.monotonic() - started > MAX_SECONDS:
            break
        text = _tidy(page.extract_text() or "")
        chars += len(text)
        title = "; ".join(titles.get(number, []))
        parts += [f"## Page {number}{f': {title}' if title else ''}", text, ""]
        done = number
    if chars < _MIN_CHARS_PER_PAGE * done:
        return None
    about = f"{count} page{'s' * (count != 1)}"
    if done < count:
        about += f", of which the first {done} are here"
    return f"[{path.name} as text: {about}. Figures are left out; ask for a page to see it.]\n" + "\n".join(parts).rstrip()


def _pdf_titles(reader: object) -> dict[int, list[str]]:
    """Section titles by page, from the bookmarks."""
    titles: dict[int, list[str]] = {}

    def walk(items: list, depth: int) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item, depth + 1)
            elif depth < 3 and item.title:
                page = reader.get_destination_page_number(item)  # type: ignore[attr-defined]
                if page is not None:
                    titles.setdefault(page + 1, []).append(" ".join(item.title.split()))

    try:
        walk(reader.outline, 0)  # type: ignore[attr-defined]
    except Exception:
        logger.debug("unreadable bookmarks", exc_info=True)
    return titles


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    # Words that were split at the end of a line can be searched again.
    text = re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _part(archive: zipfile.ZipFile, name: str) -> ElementTree.Element | None:
    try:
        data = archive.read(name)
    except KeyError:
        return None
    if b"<!DOCTYPE" in data[:2000]:
        raise ValueError("a document type is not expected in an Office file")
    return ElementTree.fromstring(data)


def _docx(archive: zipfile.ZipFile) -> tuple[str, list[str]]:
    root = _part(archive, "word/document.xml")
    body = root.find(f"{_W}body") if root is not None else None
    out: list[str] = []
    for block in body if body is not None else ():
        if block.tag == f"{_W}p":
            out.append(_paragraph(block))
        elif block.tag == f"{_W}tbl":
            for row in block.iter(f"{_W}tr"):
                cells = (" ".join(_run_text(p) for p in cell.iter(f"{_W}p")).strip() for cell in row.findall(f"{_W}tc"))
                out.append("| " + " | ".join(cells) + " |")
            out.append("")
    return "a document", out


def _run_text(paragraph: ElementTree.Element) -> str:
    parts = []
    for node in paragraph.iter():
        if node.tag == f"{_W}t":
            parts.append(node.text or "")
        elif node.tag == f"{_W}tab":
            parts.append("\t")
        elif node.tag == f"{_W}br":
            parts.append("\n")
    return "".join(parts)


def _paragraph(paragraph: ElementTree.Element) -> str:
    text = _run_text(paragraph).rstrip()
    style = paragraph.find(f"{_W}pPr/{_W}pStyle")
    name = style.get(f"{_W}val", "") if style is not None else ""
    if text and (level := re.fullmatch(r"(?:Heading|berschrift|Titre)(\d)", name)):
        return f"{'#' * int(level[1])} {text}"
    if text and name == "Title":
        return f"# {text}"
    return f"- {text}" if text and paragraph.find(f"{_W}pPr/{_W}numPr") is not None else text


def _numbered(archive: zipfile.ZipFile, pattern: str) -> Iterator[tuple[int, str]]:
    found = ((re.fullmatch(pattern, name), name) for name in archive.namelist())
    yield from sorted((int(match[1]), name) for match, name in found if match)


def _pptx(archive: zipfile.ZipFile) -> tuple[str, list[str]]:
    out: list[str] = []
    count = 0
    for number, name in _numbered(archive, r"ppt/slides/slide(\d+)\.xml"):
        count += 1
        lines = _slide_lines(_part(archive, name))
        out += [f"## Slide {number}: {lines[0] if lines else '(no text)'}", *lines[1:]]
        notes = _slide_lines(_part(archive, f"ppt/notesSlides/notesSlide{number}.xml"))
        if notes := [line for line in notes if not line.isdigit()]:
            out += ["Notes:", *notes]
        out.append("")
    return f"{count} slide{'s' * (count != 1)}", out


def _slide_lines(root: ElementTree.Element | None) -> list[str]:
    if root is None:
        return []
    texts = ("".join(node.text or "" for node in p.iter(f"{_A}t")).strip() for p in root.iter(f"{_A}p"))
    return [text for text in texts if text]


def _xlsx(archive: zipfile.ZipFile) -> tuple[str, list[str]]:
    strings = _part(archive, "xl/sharedStrings.xml")
    shared = ["".join(t.text or "" for t in item.iter(f"{_S}t")) for item in strings] if strings is not None else []
    book = _part(archive, "xl/workbook.xml")
    links = _part(archive, "xl/_rels/workbook.xml.rels")
    targets = {link.get("Id"): link.get("Target", "") for link in links} if links is not None else {}
    out: list[str] = []
    sheets = list(book.iter(f"{_S}sheet")) if book is not None else []
    for position, sheet in enumerate(sheets, 1):
        # Some writers leave the list of targets out and rely on the order.
        target = (targets.get(sheet.get(_REL)) or f"worksheets/sheet{position}.xml").lstrip("/")
        root = _part(archive, target if target.startswith("xl/") else f"xl/{target}")
        rows = list(root.iter(f"{_S}row")) if root is not None else []
        out.append(f"## Sheet: {sheet.get('name')} ({len(rows)} rows)")
        for row in rows[:MAX_SHEET_ROWS]:
            cells = _row_cells(row, shared)
            if any(cells):
                out.append(f"{row.get('r')}| " + " | ".join(cells))
        if len(rows) > MAX_SHEET_ROWS:
            out.append(f"[{len(rows) - MAX_SHEET_ROWS} more rows are not here]")
        out.append("")
    return f"{len(sheets)} sheet{'s' * (len(sheets) != 1)}, values without formulas", out


def _row_cells(row: ElementTree.Element, shared: list[str]) -> list[str]:
    cells: list[str] = []
    for cell in row.iter(f"{_S}c"):
        column = 0
        for letter in re.match(r"[A-Z]*", cell.get("r", ""))[0]:  # type: ignore[index]
            column = 26 * column + ord(letter) - 64
        # Empty cells are not in the file.
        cells += [""] * (column - 1 - len(cells))
        value = cell.find(f"{_S}v")
        text = value.text or "" if value is not None else "".join(t.text or "" for t in cell.iter(f"{_S}t"))
        if cell.get("t") == "s" and text:
            text = shared[int(text)]
        elif cell.get("t") == "b":
            text = "true" if text == "1" else "false"
        cells.append(" ".join(text.split()))
    return cells
