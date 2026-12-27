"""Copy to packages/timefmt/tests/ and run. From fix c271328b."""
import pytest
from timefmt import parse_until

NOW = 1_700_000_000.0


@pytest.mark.parametrize("value", ["+²h", "+" + "9" * 400 + "d", "+٣h"])
def test_odd_counts_are_none_not_errors(value: str) -> None:
    assert parse_until(value, NOW) is None
