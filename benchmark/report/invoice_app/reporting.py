from __future__ import annotations

from datetime import date


def days_overdue(due_on: date, as_of: date) -> int:
    return max(0, (as_of - due_on).days)


def aging_bucket(days_overdue: int) -> str:
    if days_overdue <= 0:
        return "current"
    if days_overdue < 30:
        return "1-30"
    if days_overdue <= 60:
        return "31-60"
    if days_overdue <= 90:
        return "61-90"
    return "90+"
