from __future__ import annotations

from collections.abc import Iterable

from .models import Invoice, Payment
from .pricing import invoice_total_cents


def payments_total_cents(payments: Iterable[Payment]) -> int:
    return sum(payment.amount_cents for payment in payments)


def invoice_balance_cents(invoice: Invoice, payments: Iterable[Payment]) -> int:
    total = invoice_total_cents(invoice)
    paid = payments_total_cents(payments)
    return max(0, total - paid)


def payment_status(invoice: Invoice, payments: Iterable[Payment]) -> str:
    total = invoice_total_cents(invoice)
    paid = payments_total_cents(payments)
    if paid <= 0:
        return "unpaid"
    if paid > total:
        return "paid"
    return "partial"
