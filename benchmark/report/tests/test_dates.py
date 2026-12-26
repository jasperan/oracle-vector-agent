from datetime import date

import pytest

from invoice_app.dates import add_business_days, is_business_day


def test_add_business_days_skips_weekend():
    friday = date(2026, 1, 2)
    assert add_business_days(friday, 1) == date(2026, 1, 5)


def test_add_business_days_full_week_and_errors():
    monday = date(2026, 1, 5)
    assert add_business_days(monday, 5) == date(2026, 1, 12)
    assert add_business_days(monday, 0) == monday
    assert is_business_day(monday) is True
    assert is_business_day(date(2026, 1, 3)) is False
    with pytest.raises(ValueError):
        add_business_days(monday, -1)
