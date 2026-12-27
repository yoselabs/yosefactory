from any_stall import Health, Stall


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_an_advance_exactly_one_window_old_still_counts_in_the_held_detector() -> None:
    clock = FakeClock()
    stall = Stall(clock, window_s=60.0)
    stall.advanced()
    clock.now += 60.0
    stall.idle()
    verdict = stall.verdict()
    assert verdict.advanced == 1
    assert verdict.health is Health.OK
