"""The savings report; needs no database."""
from __future__ import annotations

import pytest

from oracle_vector_agent.cli import build_parser, render_savings
from oracle_vector_agent.oracle.config import input_price


def savings(**changes) -> dict:
    return {
        "sessions": 4,
        "since": "2026-12-22",
        "events": 10,
        "in_tokens": 2_000_000,
        "out_tokens": 500_000,
        "recalls": 3,
        "recalled_tokens": 100_000,
        "saved_tokens": 1_500_000,
        "reduction": 0.75,
        "saved_usd": 6.0,
        "input_price": 1.0,
        "unpriced_tokens": 0,
        "tools": [{"tool": "bash", "events": 10, "shaped": 9, "in_tokens": 2_000_000, "out_tokens": 400_000}],
        **changes,
    }


def test_report_shows_tokens_and_cost():
    report = render_savings(savings())
    assert "2,000,000 -> 500,000 tokens, with 100,000 read back later" in report
    assert "1,500,000 tokens (75%)" in report
    assert "$6.00 less, $1.50 per session (4 sessions)" in report
    assert "all sessions since 2026-12-22" in report
    assert "--input-price" not in report
    assert report.isascii()


def test_report_says_when_the_price_is_assumed():
    report = render_savings(savings(unpriced_tokens=500_000, input_price=0.25, saved_usd=0.0034, sessions=1), "abc")
    assert "500,000 saved tokens have no known model price and use $0.2500 per million" in report
    assert "about $0.0034 less\n" in report
    assert "session abc" in report


def test_report_without_events():
    assert render_savings(savings(events=0, tools=[], since=None)).startswith("No savings recorded")


@pytest.mark.parametrize("price", ["-1", "nan", "cheap"])
def test_bad_prices_are_refused(price, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        build_parser().parse_args(["stats", "--input-price", price])
    assert "--input-price" in capsys.readouterr().err
    monkeypatch.setenv("ORACLE_VECTOR_AGENT_INPUT_PRICE", price)
    with pytest.raises(ValueError):
        input_price()
