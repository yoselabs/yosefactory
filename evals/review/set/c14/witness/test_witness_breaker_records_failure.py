"""Copy to packages/http-fetch/tests/ and run. From fix 1fcaf98c."""
from typing import Any, Self

from curl_cffi.requests import exceptions as ce
from http_fetch import FetchVerdict, fetch_bytes
from test_http_fetch import _patch_session


class _CountingBreaker:
    def __init__(self) -> None:
        self.failures = 0
        self.calls = 0

    async def __aenter__(self) -> Self:
        self.calls += 1
        return self

    async def __aexit__(self, exc_type: object, *_: object) -> bool:
        if exc_type is not None:
            self.failures += 1
        return False


async def test_a_transport_failure_is_recorded_by_the_breaker(monkeypatch: Any) -> None:
    _patch_session(monkeypatch, ce.Timeout("slow"))
    breaker = _CountingBreaker()
    result = await fetch_bytes("https://example.com/", breaker=breaker)
    assert result.verdict is FetchVerdict.timeout
    assert breaker.calls == 1
    assert breaker.failures == 1
