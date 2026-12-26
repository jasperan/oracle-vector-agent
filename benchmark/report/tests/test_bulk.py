import pytest

from invoice_app.models import LineItem
from invoice_app.pricing import line_total_cents


@pytest.mark.parametrize("amount", list(range(1, 451)))
def test_bulk_line_total_round_trip(amount):
    item = LineItem("bulk-sku", 1, amount)
    assert line_total_cents(item) == amount
