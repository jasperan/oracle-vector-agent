"""Read PDF and Office files as text.

Agents that open such a file get bytes, an error, or a picture of every page.
The text is a fraction of that. Pages, slides, and sheets become headings, so
the engine can show a long document as a map with the relevant passages.
"""
from __future__ import annotations

import logging
import posixpath
import re
import shlex
import time
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

from .shaping.types import ShapeInput

logger = logging.getLogger(__name__)

NOTEBOOK = ".ipynb"
EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx", NOTEBOOK}
MAX_BYTES = 60_000_000
# A hook waits for the answer, so a long file is read as far as this allows.
MAX_SECONDS = 8.0
# XML of a small archive can unpack to gigabytes, and takes ten times its size in memory.
MAX_UNPACKED_BYTES = 40_000_000
MAX_SHEET_ROWS = 5000
MAX_CHARS = 1_000_000
# Scanned pages have next to no text; only the picture helps there.
_MIN_CHARS_PER_PAGE = 40
# So many empty cells in a row are written out.
_MAX_GAP = 30
_PRINTERS = {"cat", "head", "tail", "less", "more", "bat", "strings"}

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


# Settings, and where a passage stood before a tracked move.
_NOT_TEXT = {f"{_W}{name}" for name in ("pPr", "rPr", "sectPr", "sdtPr", "moveFrom")}


def _document_path(input_: ShapeInput) -> Path | None:
    """The document that this call tried to show."""
    name = input_.path
    if input_.tool == "bash":
        try:
            words = shlex.split(input_.command or "")
        except ValueError:
            return None
        # Only a command that prints this one file and nothing else; its output is replaced.
        if len(words) != 2 or words[0] not in _PRINTERS:
            return None
        name = words[1]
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
        about, parts = {".docx": _docx, ".pptx": _pptx, ".xlsx": _xlsx}[kind](_Archive(archive))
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


class _Archive:
    """The XML parts of an Office file. All of them together may not unpack to more than a limit."""

    def __init__(self, archive: zipfile.ZipFile):
        self._archive = archive
        self._room = MAX_UNPACKED_BYTES
        self.names = set(archive.namelist())

    def part(self, name: str) -> ElementTree.Element | None:
        if name not in self.names:
            return None
        with self._archive.open(name) as file:
            # The size that the archive states may be wrong.
            data = file.read(self._room + 1)
        self._room -= len(data)
        if self._room < 0:
            raise ValueError("the file unpacks to more than is reasonable")
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise ValueError("a document type is not expected in an Office file")
        return ElementTree.fromstring(data)

    def links(self, name: str) -> dict[str, tuple[str, str]]:
        """What the part points to: the kind and the name of each target, by id."""
        folder, _, file = name.rpartition("/")
        root = self.part(f"{folder}/_rels/{file}.rels")
        return {
            link.get("Id", ""): (
                link.get("Type", "").rpartition("/")[2],
                posixpath.normpath(posixpath.join("/", folder, link.get("Target", ""))).lstrip("/"),
            )
            for link in (root if root is not None else ())
        }


def _docx(archive: _Archive) -> tuple[str, list[str]]:
    root = archive.part("word/document.xml")
    body = root.find(f"{_W}body") if root is not None else None
    out = list(_blocks(body)) if body is not None else []
    for kind, mark in (("footnote", ""), ("endnote", "e")):
        notes = archive.part(f"word/{kind}s.xml")
        for note in notes if notes is not None else ():
            # The first two are the lines that separate notes from the page.
            if note.get(f"{_W}type") is None and (text := " ".join(_run_text(p) for p in note.iter(f"{_W}p")).strip()):
                out.append(f"[^{mark}{note.get(f'{_W}id')}]: {text}")
    parts = {"pictures": "media/", "charts": "charts/", "comments": "comments.xml", "headers": "header", "footers": "footer"}
    left = [what for what, start in parts.items() if any(name.startswith(f"word/{start}") for name in archive.names)]
    return f"a document{', without its ' + ', '.join(left) if left else ''}", out


def _inside(parent: ElementTree.Element, tag: str) -> Iterator[ElementTree.Element]:
    """The rows or cells of a table, also those in a form, but not those of a table inside it."""
    for child in parent:
        if child.tag == tag:
            yield child
        elif child.tag != f"{_W}tbl":
            yield from _inside(child, tag)


def _blocks(parent: ElementTree.Element) -> Iterator[str]:
    for block in parent:
        if block.tag == f"{_W}p":
            yield _paragraph(block)
        elif block.tag == f"{_W}tbl":
            for row in _inside(block, f"{_W}tr"):
                cells = (" ".join(_run_text(p) for p in cell.iter(f"{_W}p")).strip() for cell in _inside(row, f"{_W}tc"))
                yield "| " + " | ".join(cells) + " |"
            yield ""
        elif block.tag not in _NOT_TEXT:
            # Forms, templates and tracked insertions put paragraphs in boxes.
            yield from _blocks(block)


def _run_text(parent: ElementTree.Element) -> str:
    parts = []
    for node in parent:
        if node.tag == f"{_W}t":
            parts.append(node.text or "")
        elif node.tag == f"{_W}tab":
            parts.append("\t")
        elif node.tag == f"{_W}br":
            parts.append("\n")
        elif node.tag in (f"{_W}footnoteReference", f"{_W}endnoteReference"):
            parts.append(f"[^{'e' * (node.tag == f'{_W}endnoteReference')}{node.get(f'{_W}id')}]")
        elif node.tag not in _NOT_TEXT:
            parts.append(_run_text(node))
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


def _pptx(archive: _Archive) -> tuple[str, list[str]]:
    show = "ppt/presentation.xml"
    root, links = archive.part(show), archive.links(show)
    order = [links[slide.get(_REL, "")][1] for slide in root.iter(f"{_P}sldId")] if root is not None else []
    out: list[str] = []
    for number, name in enumerate(order, 1):
        slide = archive.part(name)
        lines = _slide_lines(slide)
        hidden = " (hidden)" if slide is not None and slide.get("show") == "0" else ""
        out += [f"## Slide {number}{hidden}: {lines[0] if lines else '(no text)'}", *lines[1:]]
        for kind, target in archive.links(name).values():
            if kind == "notesSlide" and (notes := [line for line in _slide_lines(archive.part(target)) if not line.isdigit()]):
                out += ["Notes:", *notes]
        out.append("")
    return f"{len(order)} slide{'s' * (len(order) != 1)}, without pictures and charts", out


def _slide_lines(root: ElementTree.Element | None) -> list[str]:
    if root is None:
        return []
    texts = ("".join(node.text or "" for node in p.iter(f"{_A}t")).strip() for p in root.iter(f"{_A}p"))
    return [text for text in texts if text]


def _xlsx(archive: _Archive) -> tuple[str, list[str]]:
    strings = archive.part("xl/sharedStrings.xml")
    shared = ["".join(t.text or "" for t in item.iter(f"{_S}t")) for item in strings] if strings is not None else []
    book, links = archive.part("xl/workbook.xml"), archive.links("xl/workbook.xml")
    formats = _formats(archive.part("xl/styles.xml"))
    settings = book.find(f"{_S}workbookPr") if book is not None else None
    # Excel for Mac once counted days from 1904.
    first_day = datetime(1904, 1, 1) if settings is not None and settings.get("date1904") in ("1", "true") else datetime(1899, 12, 30)
    out: list[str] = []
    sheets = list(book.iter(f"{_S}sheet")) if book is not None else []
    for position, sheet in enumerate(sheets, 1):
        # Some writers leave the list of targets out and rely on the order.
        target = links.get(sheet.get(_REL, ""), ("", f"xl/worksheets/sheet{position}.xml"))[1]
        root = archive.part(target)
        rows = list(root.iter(f"{_S}row")) if root is not None else []
        hidden = ", hidden" if sheet.get("state", "visible") != "visible" else ""
        out.append(f"## Sheet: {sheet.get('name')} ({len(rows)} rows{hidden})")
        for row in rows[:MAX_SHEET_ROWS]:
            cells = _row_cells(row, shared, formats, first_day)
            if any(cells):
                out.append(f"{row.get('r')}| " + " | ".join(cells))
        if len(rows) > MAX_SHEET_ROWS:
            out.append(f"[{len(rows) - MAX_SHEET_ROWS} more rows are not here]")
        out.append("")
    return f"{len(sheets)} sheet{'s' * (len(sheets) != 1)}, values and not the formulas behind them", out


def _formats(styles: ElementTree.Element | None) -> list[str]:
    """What a number of each cell style is: a date, a time, a number of hours, a percentage, or just a number."""
    if styles is None:
        return []
    codes = {int(f.get("numFmtId", 0)): f.get("formatCode", "") for f in styles.iter(f"{_S}numFmt")}

    def kind(number: int) -> str:
        if number in (9, 10):
            return "percent"
        if number == 46:
            return "hours"
        if number in (18, 19, 20, 21, 45, 47):
            return "time"
        if number in (14, 15, 16, 17, 22):
            return "date"
        # `[h]:mm` counts on after 24 hours.
        if re.search(r"\[(?:h+|m+|s+)\]", codes.get(number, ""), re.IGNORECASE):
            return "hours"
        # Text in quotes and colors or locales in brackets are not part of the pattern.
        code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", codes.get(number, "")).lower().split(";")[0]
        if "%" in code:
            return "percent"
        if re.search(r"[yd]", code):
            return "date"
        return "time" if re.search(r"h|s|m", code) and "general" not in code else ""

    table = styles.find(f"{_S}cellXfs")
    return [kind(int(style.get("numFmtId", 0))) for style in (table if table is not None else ())]


def _number(text: str, kind: str, first_day: datetime) -> str:
    try:
        value = float(text)
        if kind == "percent":
            return f"{100 * value:.4f}".rstrip("0").rstrip(".") + "%"
        # A time of day that is over a day long is a sum of times.
        if kind == "hours" or (kind == "time" and 1 <= value < 366):
            seconds = round(86400 * value)
            return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"
        moment = first_day + timedelta(seconds=round(86400 * value))
    except (ValueError, OverflowError):
        return text
    if kind == "time" and value < 1:
        return moment.strftime("%H:%M:%S")
    return moment.strftime("%Y-%m-%d" if value == int(value) else "%Y-%m-%d %H:%M:%S")


def _row_cells(row: ElementTree.Element, shared: list[str], formats: list[str], first_day: datetime) -> list[str]:
    cells: list[str] = []
    for cell in row.iter(f"{_S}c"):
        name = re.match(r"[A-Z]*", cell.get("r", ""))[0]  # type: ignore[index]
        column = 0
        for letter in name[:4]:
            column = 26 * column + ord(letter) - 64
        # Empty cells are not in the file. A value far to the right says where it is.
        gap = column - 1 - len(cells)
        far = gap > _MAX_GAP
        if not far:
            cells += [""] * gap
        value = cell.find(f"{_S}v")
        kind = cell.get("t")
        style = int(cell.get("s", 0))
        text = value.text or "" if value is not None else "".join(t.text or "" for t in cell.iter(f"{_S}t"))
        if kind == "s" and text:
            text = shared[int(text)]
        elif kind == "b":
            text = "true" if text == "1" else "false"
        elif kind in (None, "n") and text and style < len(formats) and formats[style]:
            text = _number(text, formats[style], first_day)
        elif not text and (formula := cell.find(f"{_S}f")) is not None:
            text = f"={formula.text or '…'} (not calculated)"
        text = " ".join(text.split())
        cells.append(f"{name}={text}" if far else text)
    return cells
