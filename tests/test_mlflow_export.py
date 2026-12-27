"""Finished trials become rows, then MLflow runs, with unknown kept unknown and a second export updating, not duplicating."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from yosefactory import mlflow_export, usage

if TYPE_CHECKING:
    from pathlib import Path

WORKFLOW = "name: w\nsteps: []\n"


def _trial(
    repo: Path, case: str, number: int, *, workflow: Path, state: str = "done", cost: float | None = 0.5, passed: bool | None = None
) -> None:
    state_dir = repo / ".yose"
    folder = state_dir / "cases" / case
    (folder / "trials").mkdir(parents=True, exist_ok=True)
    (folder / "case.json").write_text(json.dumps({"id": case, "base": "b" * 40, "task": "fix", "env": "e", "inputs": []}), encoding="utf-8")
    run = f"case-{case}-t{number:03d}"
    (folder / "trials" / f"{number:03d}.result.json").write_text(
        json.dumps({"case": case, "trial": number, "run_id": run, "state": state, "failed_node": "" if state == "done" else "gate"}),
        encoding="utf-8",
    )
    if passed is not None:
        (folder / "trials" / f"{number:03d}.score.json").write_text(json.dumps({"pass": passed}), encoding="utf-8")
    events = state_dir / "events"
    events.mkdir(exist_ok=True)
    lines = [
        {"at": 100.0, "type": "run", "state": "start", "workflow": str(workflow)},
        {"at": 160.0, "type": "run", "state": "end", "result": state},
    ]
    (events / f"{run}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    usage.append(
        state_dir / usage.LEDGER,
        {"run": run, "license": "claude", "model": "sonnet", "input": 10, "cached": 5, "output": 3, "cost_usd": cost, "seconds": 40.0},
    )
    usage.append(
        state_dir / usage.LEDGER,
        {"run": run, "license": "claude", "model": "opus", "input": 1, "cached": 0, "output": 1, "cost_usd": cost, "seconds": 5.0},
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "direct.yaml").write_text(WORKFLOW, encoding="utf-8")
    return tmp_path


def test_collect_joins_trial_ledger_and_events(repo: Path) -> None:
    _trial(repo, "c1", 1, workflow=repo / "direct.yaml")
    (row,) = mlflow_export.collect(repo, versions={"direct.yaml": "v-direct"})
    assert (row.case, row.trial, row.workflow, row.workflow_version) == ("c1", 1, "direct.yaml", "v-direct")
    assert (row.input, row.cached, row.output, row.cost_usd, row.launches) == (11, 5, 4, 1.0, 2)
    assert (row.models, row.wall_s, row.agent_s, row.passed, row.scored) == (("opus", "sonnet"), 60.0, 45.0, True, False)


def test_unknown_cost_is_not_zero_and_a_score_file_beats_the_run_state(repo: Path) -> None:
    _trial(repo, "c1", 1, workflow=repo / "direct.yaml", cost=None, passed=False)
    (row,) = mlflow_export.collect(repo, versions={"direct.yaml": "v"})
    assert row.cost_usd is None
    assert (row.passed, row.scored) == (False, True)


def test_a_workflow_file_that_is_gone_is_an_unknown_version(repo: Path) -> None:
    _trial(repo, "c1", 1, workflow=repo / "gone.yaml")
    assert mlflow_export.collect(repo)[0].workflow_version == mlflow_export.UNKNOWN


def test_no_cases_no_rows(tmp_path: Path) -> None:
    assert mlflow_export.collect(tmp_path) == []


def test_export_makes_runs_and_a_second_export_updates_them(repo: Path, tmp_path: Path) -> None:
    mlflow = pytest.importorskip("mlflow")
    _trial(repo, "c1", 1, workflow=repo / "direct.yaml", passed=True)
    _trial(repo, "c1", 2, workflow=repo / "direct.yaml", cost=None, passed=False)
    rows = mlflow_export.collect(repo, versions={"direct.yaml": "vA"})
    store = f"sqlite:///{tmp_path / 'm.db'}"
    assert mlflow_export.export(rows, store=store) == {"made": 2, "updated": 0}
    assert mlflow_export.export(rows, store=store) == {"made": 0, "updated": 2}
    client = mlflow.MlflowClient(tracking_uri=store)
    runs = client.search_runs([client.get_experiment_by_name("yose").experiment_id], order_by=["params.trial ASC"])
    assert [r.data.params["workflow_version"] for r in runs] == ["vA", "vA"]
    assert [r.data.metrics["passed"] for r in runs] == [1.0, 0.0]
    assert "cost_usd" in runs[0].data.metrics
    assert "cost_usd" not in runs[1].data.metrics
    assert runs[1].data.tags["cost_known"] == "false"


def test_a_recorded_workflow_version_id_wins_over_the_digest(repo: Path) -> None:
    _trial(repo, "c1", 1, workflow=repo / "direct.yaml")
    result = repo / ".yose" / "cases" / "c1" / "trials" / "001.result.json"
    data = json.loads(result.read_text(encoding="utf-8"))
    result.write_text(json.dumps({**data, "workflow": "direct@1+4e5e95950890"}), encoding="utf-8")
    assert mlflow_export.collect(repo)[0].workflow_version == "direct@1+4e5e95950890"


def test_collect_runs_reads_the_scorer_layout_and_leaves_usage_unknown(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    for arm, ok in (("direct", True), ("bugfix", False)):
        folder = runs / f"{arm}-slug-a"
        folder.mkdir(parents=True)
        run = {
            "trial": f"{arm}-slug-a",
            "arm": arm,
            "repo": "shelf",
            "slug": "slug-a",
            "state": "done",
            "total_seconds": 90,
            "changed_lines": 12,
        }
        (folder / "run.json").write_text(json.dumps(run), encoding="utf-8")
        (folder / "score.json").write_text(json.dumps({"trial": folder.name, "hidden": {"pass": ok}}), encoding="utf-8")
    direct, bugfix = mlflow_export.collect_runs(runs, versions={"direct": "direct@1+abc"})[::-1]
    assert (direct.case, direct.workflow_version, direct.passed, direct.wall_s, direct.lines) == (
        "shelf/slug-a",
        "direct@1+abc",
        True,
        90.0,
        12,
    )
    assert (bugfix.workflow_version, bugfix.passed, bugfix.cost_usd, bugfix.input) == ("bugfix", False, None, None)
