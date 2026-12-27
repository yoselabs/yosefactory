from decimal import Decimal as D

from any_budget import Rates


def test_a_zero_cached_rate_bills_cached_tokens_at_zero() -> None:
    rates = Rates(input=D(3), output=D(15), cached=D(0))
    assert rates.price(input=1_000_000, output=0, cached=400_000) == D("1.8")
