from __future__ import annotations

from collections.abc import Iterable

from .models import Invoice, LineItem


def line_total_cents(item: LineItem) -> int:
    return item.quantity * item.unit_price_cents


def subtotal_cents(items: Iterable[LineItem]) -> int:
    return sum(line_total_cents(item) for item in items)


def discount_cents(subtotal_cents: int, discount_bps: int) -> int:
    if discount_bps < 0 or discount_bps > 10_000:
        raise ValueError("discount_bps must be between 0 and 10000")
    if discount_bps == 0:
        return 0
    return subtotal_cents * discount_bps // 100


def tax_cents(taxable_cents: int, tax_rate_bps: int) -> int:
    if tax_rate_bps < 0 or tax_rate_bps > 10_000:
        raise ValueError("tax_rate_bps must be between 0 and 10000")
    if tax_rate_bps == 0:
        return 0
    return taxable_cents * tax_rate_bps // 10_000


def invoice_total_cents(invoice: Invoice) -> int:
    subtotal = subtotal_cents(invoice.items)
    discount = discount_cents(subtotal, invoice.discount_bps)
    taxable = subtotal
    tax = tax_cents(taxable, invoice.tax_rate_bps)
    return subtotal - discount + tax
