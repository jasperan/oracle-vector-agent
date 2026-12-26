from datetime import date

from invoice_app.ledger import invoice_balance_cents, payment_status
from invoice_app.models import Customer, Invoice, LineItem, Payment


def make_invoice() -> Invoice:
    return Invoice(
        id="inv-1",
        customer=Customer("c-1", "Ada"),
        items=(LineItem("widget", 2, 500),),
        issued_on=date(2026, 1, 1),
    )


def test_exact_payment_marks_invoice_paid():
    invoice = make_invoice()
    assert payment_status(invoice, [Payment(invoice.id, 1000)]) == "paid"
    assert invoice_balance_cents(invoice, [Payment(invoice.id, 1000)]) == 0


def test_unpaid_partial_and_overpaid_statuses():
    invoice = make_invoice()
    assert payment_status(invoice, []) == "unpaid"
    assert payment_status(invoice, [Payment(invoice.id, 400)]) == "partial"
    assert payment_status(invoice, [Payment(invoice.id, 1200)]) == "paid"
