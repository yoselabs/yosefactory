"""Copy to packages/any-clock/tests/ and run. From fix 36a6f892."""
import pytest
from any_clock import PhaseClock


def test_elapsed_must_be_finite() -> None:
    with pytest.raises(ValueError, match="elapsed"):
        PhaseClock(lambda: 0.0, elapsed=float("inf"))
