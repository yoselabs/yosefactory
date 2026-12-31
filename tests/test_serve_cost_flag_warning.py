from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from tests.cost_runs import SLOTS, Clock, card, finished_run, running_run
from yosefactory.serve.fake import lease_slots
from yosefactory.serve.model import ReadModel
from yosefactory.watch import Limits, scan_repo

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.serve.sources import Row

_DEFAULT = Limits()


def _history(repo: Path, clock: Clock, *costs: float, prefix: str = "past") -> None:
    for n, cost in enumerate(costs):
        finished_run(repo, f"{prefix}-{n}", clock, cost)


def _card_flag(repo: Path, limits: Limits = _DEFAULT) -> tuple[object, object] | None:
    model = ReadModel(repo, slots=lease_slots(repo, SLOTS), limits=limits)
    model.refresh()
    flag = card(model.snapshot_tree(), "now").get("costFlag")
    assert flag is None or isinstance(flag, dict)
    return (flag["spent"], flag["usual"]) if flag else None


def _warning(repo: Path, clock: Clock, limits: Limits = _DEFAULT) -> tuple[object, object] | None:
    by_run = scan_repo(repo, clock.now, limits=limits)["by_run"]
    assert isinstance(by_run, dict)
    mine: list[Row] = by_run.get("now", [])
    found = [w for w in mine if w["code"] == "cost_vs_usual"]
    assert len(found) <= 1
    return (found[0]["observed"], found[0]["expected"]) if found else None


@pytest.mark.parametrize(("spent", "expected"), [(0.2, (0.2, 0.1)), (0.1999, None)], ids=["at", "just-below"])
def test_the_flag_and_the_warning_share_the_threshold(tmp_path: Path, spent: float, expected: tuple[float, float] | None) -> None:
    clock = Clock()
    _history(tmp_path, clock, 0.1, 0.1, 0.1)
    _run = running_run(tmp_path, "now", clock, spent)

    assert _card_flag(tmp_path) == expected
    assert _warning(tmp_path, clock) == expected


def test_the_flag_and_the_warning_agree_after_the_usual_cost_moves(tmp_path: Path) -> None:
    clock = Clock()
    _history(tmp_path, clock, 0.1, 0.2, 0.3)
    _run = running_run(tmp_path, "now", clock, 0.5)
    assert _card_flag(tmp_path) == _warning(tmp_path, clock) == (0.5, 0.2)

    finished_run(tmp_path, "during", clock, 0.4)

    assert _card_flag(tmp_path) == _warning(tmp_path, clock) == (0.5, 0.25)


@dataclass(frozen=True, slots=True)
class Release:
    """A run and a release that changes its verdict: ``before`` under the default limits, ``after`` under ``limits``."""

    history: tuple[float, ...]
    spent: float
    limits: Limits
    before: tuple[float, float] | None
    after: tuple[float, float] | None
    later: float = 0.5  # the cost of runs that finish after an ended run, chosen so that counting them changes a verdict


_RELEASES = [
    pytest.param(Release((0.1, 0.1, 0.1), 0.25, Limits(usual_cost=3.0), (0.25, 0.1), None), id="multiple-raised"),
    pytest.param(Release((0.1, 0.1, 0.1), 0.17, Limits(usual_cost=1.5), None, (0.17, 0.1)), id="multiple-lowered"),
    pytest.param(Release((0.1, 0.1, 0.1), 0.25, Limits(history_min=4), (0.25, 0.1), None, later=0.1), id="history-min-raised"),
    pytest.param(Release((0.1, 0.1), 0.25, Limits(history_min=2), None, (0.25, 0.1)), id="history-min-lowered"),
]


@pytest.mark.parametrize("case", _RELEASES)
def test_a_running_run_follows_a_new_releases_limits(tmp_path: Path, case: Release) -> None:
    clock = Clock()
    _history(tmp_path, clock, *case.history)
    _run = running_run(tmp_path, "now", clock, case.spent)
    assert _card_flag(tmp_path) == _warning(tmp_path, clock) == case.before

    assert _card_flag(tmp_path, case.limits) == _warning(tmp_path, clock, case.limits) == case.after


@pytest.mark.parametrize("case", _RELEASES)
def test_an_ended_run_is_judged_by_new_limits_against_the_history_at_its_end(tmp_path: Path, case: Release) -> None:
    clock = Clock()
    _history(tmp_path, clock, *case.history)
    running_run(tmp_path, "now", clock, case.spent).finish()
    _history(tmp_path, clock, *[case.later] * 4, prefix="later")

    assert _card_flag(tmp_path) == case.before
    assert _card_flag(tmp_path, case.limits) == case.after
