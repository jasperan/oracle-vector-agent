from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Customer:
    id: str
    name: str
    tax_exempt: bool = False


@dataclass(frozen=True)
class LineItem:
    sku: str
    quantity: int
    unit_price_cents: int


@dataclass(frozen=True)
class Invoice:
    id: str
    customer: Customer
    items: tuple[LineItem, ...]
    tax_rate_bps: int = 0
    discount_bps: int = 0
    issued_on: date = date(2026, 1, 1)
    due_on: date | None = None


@dataclass(frozen=True)
class Payment:
    invoice_id: str
    amount_cents: int
    paid_on: date | None = None
