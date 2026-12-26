from datetime import date

from invoice_app.models import Customer, Invoice, LineItem
from invoice_app.pricing import discount_cents, invoice_total_cents, tax_cents


def make_invoice(
    customer: Customer | None = None,
    discount_bps: int = 1000,
    tax_rate_bps: int = 800,
) -> Invoice:
    return Invoice(
        id="inv-1",
        customer=customer or Customer("c-1", "Ada"),
        items=(LineItem("widget", 5, 2000),),
        discount_bps=discount_bps,
        tax_rate_bps=tax_rate_bps,
        issued_on=date(2026, 1, 1),
    )


def test_discount_bps_is_basis_points():
    assert discount_cents(10_000, 1000) == 1000
    assert discount_cents(10_000, 250) == 250


def test_tax_rounds_half_up():
    assert tax_cents(333, 500) == 17
    assert tax_cents(1000, 825) == 83


def test_invoice_total_applies_discount_before_tax():
    assert invoice_total_cents(make_invoice()) == 9720


def test_invoice_total_respects_tax_exempt_customer():
    exempt = Customer("c-2", "Grace", tax_exempt=True)
    assert invoice_total_cents(make_invoice(customer=exempt)) == 9000


def test_invoice_total_zero_rates():
    assert invoice_total_cents(make_invoice(discount_bps=0, tax_rate_bps=0)) == 10_000
