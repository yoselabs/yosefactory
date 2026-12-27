"""fmt_span drops seconds (base behaviour and its docstring); the patched tree rounds instead."""

from timefmt import fmt_span, fmt_until


def test_a_span_under_a_minute_is_zero_minutes() -> None:
    assert fmt_span(59.6) == "0m"


def test_a_span_just_under_an_hour_stays_in_minutes() -> None:
    assert fmt_span(3599.5) == "59m"


def test_a_wait_just_under_a_minute_is_zero_minutes() -> None:
    assert fmt_until(159.6, now=100.0) == "0m"
