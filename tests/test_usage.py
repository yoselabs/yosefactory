"""Where the ledger lives, the gate's verdict on a run's launches and the summary ``yose usage`` shows."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from any_usage import Ledger, Row

from yosefactory import usage

if TYPE_CHECKING:
    from pathlib import Path

NOW = 1_800_000_000.0


def _row(attempt: str, run: str = "r1", **kw: object) -> Row:
    base: dict[str, object] = {"at": NOW - 60, "license": "claude", "model": "sonnet", "state": "done", "run": run}
    return Row(attempt, **(base | kw))  # pyrefly: ignore[bad-argument-type]


def test_the_ledger_lives_in_the_owners_state_folder_never_in_the_repo(tmp_path: Path) -> None:
    repo = tmp_path / "work" / "repo"
    path = usage.ledger_path(repo, {"HOME": str(tmp_path / "home")})
    assert path.is_relative_to(tmp_path / "home" / ".local" / "state" / "yose")
    assert not path.is_relative_to(repo)
    assert path != usage.ledger_path(tmp_path / "other" / "repo", {"HOME": str(tmp_path / "home")})  # same name, another repo
    assert usage.ledger_path(repo, {"XDG_STATE_HOME": str(tmp_path / "s")}).is_relative_to(tmp_path / "s" / "yose")


def test_a_gate_judges_the_finished_launches_of_its_run_that_have_no_verdict_yet(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / usage.LEDGER)
    ledger.settle(_row("a1"))
    ledger.settle(_row("b1", run="r2"))
    ledger.reserve(_row("a9", state="reserved"))  # still running: nothing to judge
    assert usage.judge(ledger, "r1", ok=False) == 1
    ledger.settle(_row("a2"))  # the repair
    assert usage.judge(ledger, "r1", ok=True) == 1
    verdicts = {row.attempt_id: row.disposition for row in ledger.read()}
    assert verdicts == {"a1": "rejected", "b1": "", "a9": "", "a2": "accepted"}


def test_the_summary_counts_accepted_launches_and_says_until_when_a_license_is_closed() -> None:
    rows = [
        _row("a1", input=10, cached=4, output=2, requests=1, cost_usd=Decimal("0.5"), seconds=3.0, disposition="accepted"),
        _row("a2", input=20, cached=0, output=1, requests=2, seconds=1.0),
        _row("a3", model="opus", state="failed", exhaustion="window_exhausted", window="five_hour", resets_at=NOW + 900, seconds=1.0),
    ]
    opus, sonnet = usage.summary(rows, NOW)
    assert (sonnet["launches"], sonnet["done"], sonnet["accepted"], sonnet["input"], sonnet["cost_usd"]) == (2, 2, 1, 30, None)
    assert sonnet["exhausted_until"] == NOW + 900  # the five-hour window closes the whole license
    assert (opus["model"], opus["done"], opus["accepted"]) == ("opus", 0, 0)
