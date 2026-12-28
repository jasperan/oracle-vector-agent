# /// script
# requires-python = ">=3.11"
# dependencies = ["openpyxl"]
# ///
"""Make the invented inputs of the README's examples: a workbook, and the web page in the two screenshots.

    uv run docs/diagrams/inputs/make.py

Needs Google Chrome. The two pictures show the same page: ``retina.png`` on a high-density
display, and ``dense.png`` on a large ordinary one, where the letters have half as many pixels.
"""
from __future__ import annotations

import datetime as dt
import random
import subprocess
import tempfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

HERE = Path(__file__).parent
FONTS = HERE.parents[1] / "page/fonts"


def workbook() -> None:
    book = Workbook()
    plan = book.active
    plan.title = "Launch plan"
    rows = [
        ("Task", "Owner", "Due", "Budget", "Done"),
        ("Photograph the new range", "Grace", dt.date(2027, 1, 11), 2400, 1),
        ("Translate the shop into French", "Ada", dt.date(2027, 1, 18), 3150, 0.6),
        ("Load test the checkout", "Linus", dt.date(2027, 1, 20), 800, 0.25),
        ("Print the catalogue", "Grace", dt.date(2027, 1, 22), 5600, 0),
        ("Brief the support team", "Edsger", dt.date(2027, 1, 25), 0, 0),
    ]
    for row in rows:
        plan.append(row)
    for r in range(2, len(rows) + 1):
        plan.cell(r, 3).number_format = "yyyy-mm-dd"
        plan.cell(r, 4).number_format = "#,##0"
        plan.cell(r, 5).number_format = "0%"
    risks = book.create_sheet("Risks")
    for row in (("Risk", "What we do about it"), ("The printer needs ten days", "Send the files by 12 January"), ("French returns policy is not approved", "Ask legal this week")):
        risks.append(row)
    for sheet in book:
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for column, width in zip("ABCDE", (32, 34, 12, 10, 8)):
            sheet.column_dimensions[column].width = width
    book.save(HERE / "plan.xlsx")


STYLE = """
@font-face{font-family:Geist;src:url(file://FONTS/Geist-Variable.woff2);font-weight:100 900}
*{box-sizing:border-box;margin:0}body{font:14px/20px Geist;color:#1c2326;background:#f4f6f6;height:100vh;overflow:hidden}
main{padding:28px 36px}h1{font-size:24px;line-height:32px;font-weight:600;margin-bottom:20px}
table{border-collapse:collapse;width:100%;background:#fff;border:1px solid #dde3e4}
td,th{text-align:left;padding:9px 16px;border-bottom:1px solid #e8eced;font-variant-numeric:tabular-nums;white-space:nowrap}
th{color:#5d6b6f;font-weight:500}.n{text-align:right}.failed{color:#b4321f;font-weight:600}
.dense{font-size:11px;line-height:14px}.dense td,.dense th{padding:3px 10px}.dense main{columns:3;column-gap:24px;padding:20px}.dense h1{display:none}
"""


def orders(count: int) -> str:
    pick = random.Random(4)
    names = ["Ada Byron", "Grace Murray", "Linus Berg", "Edsger Vos", "Barbara Lindt", "Donald Fry", "Radia Holm", "Ken Marsh"]
    rows = []
    for i in range(count):
        state = "Failed" if i in (7, 60, 101) else "Paid"
        rows.append(f'<tr><td>{4100 + i}</td><td>{pick.choice(names)}</td><td>2026-12-{1 + i % 28:02}</td><td class="n">{pick.randint(900, 98000) / 100:.2f}</td><td class="{state.lower()}">{state}</td></tr>')
    return f'<table><tr><th>Order</th><th>Customer</th><th>Date</th><th class="n">Total, EUR</th><th>Status</th></tr>{"".join(rows)}</table>'


def screenshots() -> None:
    style = STYLE.replace("FONTS", str(FONTS))
    for name, count, size, scale in (("retina", 15, "1280,720", 2), ("dense", 200, "2560,1440", 1)):
        with tempfile.NamedTemporaryFile("w", suffix=".html") as page:
            page.write(f'<!doctype html><meta charset="utf-8"><style>{style}</style><body class="{name}"><main><h1>Orders</h1>{orders(count)}</main>')
            page.flush()
            subprocess.run(
                ["google-chrome", "--headless=new", "--no-sandbox", "--hide-scrollbars", f"--window-size={size}", f"--force-device-scale-factor={scale}",
                 "--virtual-time-budget=2000", f"--screenshot={HERE / name}.png", f"file://{page.name}"],
                check=True, capture_output=True,
            )


workbook()
screenshots()
