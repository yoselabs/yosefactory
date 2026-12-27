"""capture()'s default drain is 2.0 s at base (README: `drain=2.0`); the patched tree makes it 5.0 s."""

import inspect
import time

from stream_proc.capture import capture


def test_the_default_drain_is_two_seconds() -> None:
    assert inspect.signature(capture).parameters["drain"].default == 2.0


def test_a_pipe_holder_delays_the_result_by_about_two_seconds() -> None:
    t0 = time.monotonic()
    got = capture(["sh", "-c", "sleep 30 & echo hi"], timeout=20)
    assert got.exit == 0
    assert time.monotonic() - t0 < 4.0
