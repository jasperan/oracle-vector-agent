from datetime import date

from invoice_app.reporting import aging_bucket, days_overdue


def test_thirty_days_is_in_first_overdue_bucket():
    assert aging_bucket(30) == "1-30"


def test_aging_bucket_boundaries_and_days_overdue():
    assert aging_bucket(0) == "current"
    assert aging_bucket(1) == "1-30"
    assert aging_bucket(31) == "31-60"
    assert aging_bucket(60) == "31-60"
    assert aging_bucket(61) == "61-90"
    assert aging_bucket(90) == "61-90"
    assert aging_bucket(91) == "90+"
    assert days_overdue(date(2026, 1, 1), date(2026, 1, 31)) == 30
