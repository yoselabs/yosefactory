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


def test_a_reset_too_far_off_is_cut_and_one_already_over_is_unknown() -> None:
    far = _row(state="failed", exhaustion="window_exhausted", window="five_hour", resets_at=4e9, seconds=10.0)
    assert usage.blocked([far], NOW, 1800) == {"claude": NOW - 50 + 8 * 24 * 3600}
    over = _row(state="failed", exhaustion="window_exhausted", window="five_hour", resets_at=1, seconds=10.0)
    assert usage.blocked([over], NOW, 1800) == {"claude": NOW - 50 + 1800}


def test_accepted_work_is_counted_per_license_from_gate_and_run_rows() -> None:
    rows = [
        _row(run="r1"),
        usage.gate_row("r1", "checks", 1, ok=False, at=NOW - 50),
        _row(run="r1"),
        usage.gate_row("r1", "checks", 2, ok=True, at=NOW - 40),
        usage.run_row("r1", "done", NOW - 30),
        _row(run="r2"),
        usage.run_row("r2", "waiting", NOW - 20),
        _row(run="r3"),
        usage.run_row("r3", "failed", NOW - 10),
    ]
    (line,) = usage.report(rows, NOW)
    assert (line["launches"], line["runs"], line["accepted_runs"], line["runs_with_a_red_gate"]) == (4, 3, 1, 1)
    assert usage.blocked(rows, NOW, 1800) == {}


def test_the_ledger_lives_in_the_owners_state_folder_never_in_the_repo(tmp_path: Path) -> None:
    repo = tmp_path / "work" / "repo"
    path = usage.ledger_path(repo, {"HOME": str(tmp_path / "home")})
    assert path.is_relative_to(tmp_path / "home" / ".local" / "state" / "yose")
    assert not path.is_relative_to(repo)
    assert path != usage.ledger_path(tmp_path / "other" / "repo", {"HOME": str(tmp_path / "home")})  # same name, another repo
    assert usage.ledger_path(repo, {"XDG_STATE_HOME": str(tmp_path / "s")}).is_relative_to(tmp_path / "s" / "yose")
