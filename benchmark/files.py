"""Write the second benchmark project: short modules padded with helpers, 463 tests, 9 bugs. Names and code are invented."""
import pathlib, subprocess, sys, textwrap
root = pathlib.Path(sys.argv[1]); (root/"billing").mkdir(parents=True); (root/"tests").mkdir()
w = lambda p, t: (root/p).write_text(textwrap.dedent(t).lstrip())
filler = "\n\n".join(f'def _format_code_{i}(value):\n    """Format internal code {i}."""\n    text = str(value).strip().upper()\n    return f"{{text}}-{i:03d}" if text else "NONE-{i:03d}"' for i in range(25))
w("billing/__init__.py", ""); w("tests/__init__.py", "")
w("billing/money.py", '''
from decimal import ROUND_HALF_UP, Decimal


def to_cents(amount):
    """Convert a decimal string to integer cents, rounding half up."""
    return int((Decimal(amount) * 100).quantize(Decimal("1")))


def split(total, parts):
    """Split cents into parts that differ by at most one and add up to the total."""
    base = total // parts
    return [base] * parts
''')
w("billing/tax.py", '''
RATES = {"DE": 19, "FR": 20, "ES": 21, "IT": 22}
REDUCED = {"DE": 7, "FR": 5, "ES": 10, "IT": 10}


def tax(cents, country, reduced=False):
    """Tax in cents, rounded half up. Unknown countries pay none."""
    rate = RATES.get(country, 0) if not reduced else REDUCED.get(country, 0)
    return cents * rate // 100


def reverse_charge(seller, buyer, buyer_vat_id):
    """EU business buyers in another country account for the tax themselves."""
    return bool(buyer_vat_id) and seller in RATES and buyer in RATES
''')
w("billing/discounts.py", '''
def tiered(quantity):
    """Percent off: 5 from 10 units, 10 from 50, 15 from 100."""
    if quantity > 100:
        return 15
    if quantity >= 50:
        return 10
    if quantity >= 10:
        return 5
    return 0


def apply(cents, *percents):
    """Apply percentages one after another, each to what the last one left."""
    return cents - cents * sum(percents) // 100
''')
w("billing/dates.py", '''
from datetime import date, timedelta


def add_month(day):
    """Same day next month, or the last day of a shorter month."""
    year, month = (day.year, day.month + 1) if day.month < 12 else (day.year, 1)
    last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(day.day, last))


def overdue_days(due, today):
    """Days past the due date; never negative."""
    return (today - due).days
''')
w("billing/invoice.py", '''
from billing.discounts import apply, tiered
from billing.tax import tax


def line_total(unit_cents, quantity):
    """Price of a line after its quantity discount."""
    return apply(unit_cents * quantity, tiered(quantity))


def total(lines, country, credit=0):
    """Net lines, less the credit note, plus tax on what remains; never below zero."""
    net = sum(line_total(unit, quantity) for unit, quantity in lines)
    return net + tax(net, country) - credit
''')
for m in ("money", "tax", "discounts", "dates", "invoice"):
    p = root/f"billing/{m}.py"; p.write_text(p.read_text() + "\n\n" + filler + "\n")
def T(name, imports, params, body, bugs): w(f"tests/test_{name}.py", f"import pytest\n{imports}\n\n\n@pytest.mark.parametrize('n', range({params}))\ndef test_{name}_regular(n):\n    {body}\n\n\n{bugs}")
T("money", "from billing.money import split, to_cents", 90, "assert to_cents(f'{n}.25') == n * 100 + 25", '''def test_half_cents_round_up():
    assert to_cents("0.125") == 13, "half a cent must round up"


def test_split_keeps_every_cent():
    assert sum(split(100, 3)) == 100, "splitting must not lose cents"
''')
T("tax", "from billing.tax import reverse_charge, tax", 95, "assert tax(n * 100, 'DE') == n * 19", '''def test_tax_rounds_half_up():
    assert tax(250, "DE") == 48, "47.5 cents of tax must round up"


def test_domestic_business_sale_is_taxed():
    assert reverse_charge("DE", "DE", "DE123") is False, "reverse charge needs two countries"
''')
T("discounts", "from billing.discounts import apply, tiered", 90, "assert tiered(n % 10) == 0 and tiered(10 + n % 40) == 5", '''def test_the_top_tier_starts_at_100():
    assert tiered(100) == 15, "100 units reach the top tier"


def test_discounts_compound():
    assert apply(10000, 10, 10) == 8100, "the second discount applies to the reduced price"
''')
T("dates", "from datetime import date, timedelta\nfrom billing.dates import add_month, overdue_days", 95, "assert overdue_days(date(2026, 1, 1), date(2026, 1, 1) + timedelta(days=n)) == n", '''def test_december_rolls_into_the_next_year():
    assert add_month(date(2026, 12, 15)) == date(2027, 1, 15), "a month after December is next year"


def test_not_yet_due_is_not_negative():
    assert overdue_days(date(2026, 5, 10), date(2026, 5, 1)) == 0, "an invoice before its due date is not overdue"
''')
T("invoice", "from billing.invoice import total", 84, "assert total([(100, 1)] * n, 'XX') == n * 100", '''def test_credit_reduces_the_taxed_amount():
    assert total([(10000, 1)], "DE", credit=5000) == 5950, "tax applies after the credit note"
''')
w("conftest.py", ""); w(".gitignore", "__pycache__\n.pytest_cache\n"); w("pytest.ini", "[pytest]\naddopts = -v\n")
