"""Compact JSON payloads and CSV/TSV files into readable row ledgers."""
from __future__ import annotations

import csv
import json
from typing import Any

from .signals import extract_words, failure_strength

MAX_ROWS = 10
MAX_COLUMNS = 8
MAX_MORE_COLUMNS = 20
MIN_ROWS = 3
_SEARCH_DEPTH = 3


def _cell(value: Any, limit: int = 72) -> str:
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    elif value is None:
        text = ""
    elif isinstance(value, bool):
        text = "true" if value else "false"
    else:
        text = str(value)
    text = text.replace("|", "\\|").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _largest_table(value: Any, path: str = "", depth: int = 0) -> tuple[str, list[dict[str, Any]]]:
    if isinstance(value, list) and value and all(isinstance(row, dict) for row in value):
        return path, value
    best: tuple[str, list[dict[str, Any]]] = ("", [])
    if isinstance(value, dict) and depth < _SEARCH_DEPTH:
        for key, child in value.items():
            found = _largest_table(child, f"{path}.{key}" if path else str(key), depth + 1)
            if len(found[1]) > len(best[1]):
                best = found
    return best


def _choose_rows(rows: list[dict[str, Any]], query: str) -> list[int]:
    """Prefer rows that report a failure or match the query; keep the last row."""
    if len(rows) <= MAX_ROWS:
        return list(range(len(rows)))
    terms = extract_words(query)

    def score(row: dict[str, Any]) -> float:
        text = " ".join(str(value) for value in row.values())
        lowered = text.lower()
        return 2 * (failure_strength(text) > 0) + sum(1 for term in terms if term in lowered)

    ranked = sorted(range(len(rows)), key=lambda i: (-score(rows[i]), i))
    return sorted(set(ranked[: MAX_ROWS - 1]) | {len(rows) - 1})


def _side_fields(value: Any, table_path: str) -> str:
    """List what sits next to the table, such as an error message or a cursor."""
    if not isinstance(value, dict):
        return ""
    table_key = table_path.split(".", 1)[0]
    parts = [f"{key}={_cell(child, 160)}" for key, child in value.items() if key != table_key]
    return "; ".join(parts[:12])


def _render_table(rows: list[dict[str, Any]], query: str, side: str = "") -> str:
    # Every row counts: a field such as `error` is often only on the row that failed.
    columns = list(dict.fromkeys(str(key) for row in rows for key in row))
    shown, more = columns[:MAX_COLUMNS], columns[MAX_COLUMNS:]
    indexes = _choose_rows(rows, query)
    out = [f"({len(rows)} rows) {'|'.join(shown)}"]
    out.extend("|".join(_cell(rows[index].get(column)) for column in shown) for index in indexes)
    if len(indexes) < len(rows):
        out.append(f"… [{len(rows) - len(indexes)} rows omitted]")
    if more:
        rest = f", and {len(more) - MAX_MORE_COLUMNS} more" if len(more) > MAX_MORE_COLUMNS else ""
        out.append(f"More columns: {', '.join(more[:MAX_MORE_COLUMNS])}{rest}")
    if side:
        out.append(f"Other fields: {side}")
    return "\n".join(out)


def compact_json(text: str, query: str = "") -> str | None:
    """Return a compact view of JSON text, or ``None`` when there is no gain."""
    value = json.loads(text)
    path, rows = _largest_table(value)
    if len(rows) >= MIN_ROWS:
        return _render_table(rows, query, _side_fields(value, path))
    if isinstance(value, list) and len(value) > MAX_ROWS and not any(isinstance(v, (dict, list)) for v in value):
        return f"({len(value)} items) " + "|".join(_cell(v, 30) for v in value[:MAX_ROWS]) + "|…"
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def compact_table(text: str, delimiter: str, query: str = "") -> str | None:
    """Return a ledger for a CSV/TSV file with a header row."""
    records = [row for row in csv.reader(text.splitlines(), delimiter=delimiter) if row]
    if len(records) <= MIN_ROWS or len(records[0]) < 2:
        return None
    header = records[0]
    return _render_table([dict(zip(header, row)) for row in records[1:]], query)
