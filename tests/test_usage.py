"""The usage ledger: rows in, what is exhausted and the per-license totals out."""

from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory import usage

if TYPE_CHECKING:
    from pathlib import Path

NOW = 1_800_000_000.0


def _row(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {"at": NOW - 60, "license": "claude", "model": "sonnet", "state": "done", "exhaustion": "none"}
    return base | kw


def test_rows_survive_a_torn_last_line(tmp_path: Path) -> None:
    path = tmp_path / ".yose" / usage.LEDGER
    usage.append(path, _row(input=5))
    with path.open("a", encoding="utf-8") as stream:
        stream.write('{"at": 1, "lic')
    assert [r["input"] for r in usage.read(path)] == [5]
    assert usage.read(tmp_path / "missing.jsonl") == []


def test_a_license_is_closed_until_the_reset_its_newest_launch_reported() -> None:
    hit = _row(state="failed", exhaustion="window_exhausted", window="five_hour", resets_at=NOW + 900)
    assert usage.blocked([hit], NOW, 1800) == {"claude": NOW + 900}
    assert usage.blocked([hit], NOW + 901, 1800) == {}
    assert usage.blocked([hit, _row()], NOW, 1800) == {}  # a later launch got through


def test_a_model_window_closes_only_that_model_and_an_unknown_reset_is_retried_later() -> None:
    opus = _row(model="opus", exhaustion="window_exhausted", window="seven_day_opus", resets_at=NOW + 5000)
    credit = _row(license="codex", at=NOW - 100, exhaustion="credit_exhausted")
    assert usage.blocked([opus, credit], NOW, 1800) == {"claude/opus": NOW + 5000, "codex": NOW + 1700}


def test_the_report_sums_per_license_and_model_and_keeps_unknown_unknown() -> None:
    rows = [
        _row(input=10, cached=4, output=2, requests=1, cost_usd=0.5, seconds=3.0),
        _row(input=20, cached=0, output=1, requests=2, cost_usd=None, seconds=1.0),
        _row(model="opus", state="failed", exhaustion="window_exhausted", window="five_hour", resets_at=NOW + 900),
    ]
    opus, sonnet = usage.report(rows, NOW)
    assert (sonnet["launches"], sonnet["done"], sonnet["input"], sonnet["cost_usd"]) == (2, 2, 30, None)
    assert sonnet["exhausted_until"] == NOW + 900  # the five-hour window closes the whole license
    assert (opus["model"], opus["done"], opus["input"]) == ("opus", 0, None)


def test_a_launch_that_did_not_finish_says_nothing_about_quota() -> None:
    hit = _row(state="failed", exhaustion="usage_credits", window="five_hour", resets_at=NOW + 900)
    assert usage.blocked([hit, _row(state="failed", reason="hung")], NOW, 1800) == {"claude": NOW + 900}
