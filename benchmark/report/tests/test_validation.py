from datetime import date

import pytest

from invoice_app.models import Customer, Invoice, LineItem
from invoice_app.validation import validate_invoice


def make_invoice(quantity: int = 1, unit_price_cents: int = 100) -> Invoice:
    return Invoice(
        id="inv-v",
        customer=Customer("c-1", "Ada"),
        items=(LineItem("sku", quantity, unit_price_cents),),
        issued_on=date(2026, 1, 1),
    )


def test_quantity_must_be_positive():
    with pytest.raises(ValueError):
        validate_invoice(make_invoice(quantity=0))
    with pytest.raises(ValueError):
        validate_invoice(make_invoice(quantity=-2))


def test_valid_invoice_and_other_validation_errors():
    validate_invoice(make_invoice())
    with pytest.raises(ValueError):
        validate_invoice(make_invoice(unit_price_cents=0))
