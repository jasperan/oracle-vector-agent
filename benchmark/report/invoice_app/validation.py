from __future__ import annotations

from .models import Invoice


def validate_invoice(invoice: Invoice) -> None:
    if not invoice.items:
        raise ValueError("invoice must contain at least one item")
    if invoice.discount_bps < 0 or invoice.discount_bps > 10_000:
        raise ValueError("discount_bps must be between 0 and 10000")
    if invoice.tax_rate_bps < 0 or invoice.tax_rate_bps > 10_000:
        raise ValueError("tax_rate_bps must be between 0 and 10000")
    for item in invoice.items:
        if item.unit_price_cents <= 0:
            raise ValueError("unit_price_cents must be positive")
