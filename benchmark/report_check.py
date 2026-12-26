from __future__ import annotations

import sys
from datetime import date

root = sys.argv[1]
sys.path.insert(0, root)

from invoice_app.dates import add_business_days
from invoice_app.ledger import payment_status
from invoice_app.models import Customer, Invoice, LineItem, Payment
from invoice_app.pricing import discount_cents, invoice_total_cents, tax_cents
from invoice_app.reporting import aging_bucket
from invoice_app.validation import validate_invoice


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


check(discount_cents(25_000, 2000) == 5000, "basis-point discount")
check(discount_cents(25_000, 250) == 625, "basis-point discount scaling")
check(tax_cents(1234, 500) == 62, "tax half-up rounding")
invoice = Invoice(
    id="hidden-1",
    customer=Customer("h-1", "Held", tax_exempt=False),
    items=(LineItem("x", 3, 1000),),
    discount_bps=1500,
    tax_rate_bps=825,
    issued_on=date(2026, 1, 1),
)
# subtotal 3000, discount 450 -> 2550; tax 210.375 -> 210
check(invoice_total_cents(invoice) == 2760, "discounted invoice total")
exempt = Invoice(
    id="hidden-2",
    customer=Customer("h-2", "Exempt", tax_exempt=True),
    items=invoice.items,
    discount_bps=1500,
    tax_rate_bps=825,
    issued_on=date(2026, 1, 1),
)
check(invoice_total_cents(exempt) == 2550, "exempt invoice total")
validate_invoice(invoice)
for quantity in (0, -1):
    bad = Invoice("bad", invoice.customer, (LineItem("x", quantity, 100),))
    try:
        validate_invoice(bad)
    except ValueError:
        pass
    else:
        raise AssertionError("non-positive quantity accepted")
check(payment_status(invoice, [Payment("hidden-1", 2760)]) == "paid", "exact payment")
check(payment_status(invoice, [Payment("hidden-1", 2759)]) == "partial", "partial payment")
check(add_business_days(date(2026, 1, 5), 10) == date(2026, 1, 19), "business days")
for days, bucket in [(0, "current"), (30, "1-30"), (31, "31-60"), (60, "31-60"), (61, "61-90"), (90, "61-90"), (91, "90+")]:
    check(aging_bucket(days) == bucket, f"aging bucket {days}")
print("hidden verification passed:", root)
