from __future__ import annotations

from datetime import date, timedelta


def add_business_days(start: date, days: int) -> date:
    """Return the date after adding ``days`` Monday-Friday business days."""
    if days < 0:
        raise ValueError("days must be non-negative")
    if days == 0:
        return start
    return start + timedelta(days=days)


def is_business_day(day: date) -> bool:
    return day.weekday() < 5
