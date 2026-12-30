from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import starmap
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory import usage

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mlflow import MlflowClient

__all__ = ["DEFAULT_STORE", "TrialRow", "collect", "export", "store_uri", "workflow_version"]

DEFAULT_STORE = ""
_COUNTS = ("input", "cached", "output")
UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class TrialRow:
    run_id: str
    case: str
    trial: int
    workflow: str
    workflow_version: str
    state: str
    passed: bool | None
    scored: bool
    models: tuple[str, ...]
    licenses: tuple[str, ...]
    launches: int
    input: int | None
    cached: int | None
    output: int | None
    cost_usd: float | None
    wall_s: float | None
    started_at: float | None
    agent_s: float | None
    failed_node: str
    base: str
    task_sha: str
    params: dict[str, str] = field(default_factory=dict)


def workflow_version(path: Path) -> str:
    if not path.is_file():
        return UNKNOWN
    import any_workflow

    plan = any_workflow.compile_plan(any_workflow.load(path.read_text(encoding="utf-8")))
    return plan.digest[:12]


def collect(repo: Path, *, versions: Mapping[str, str] | None = None) -> list[TrialRow]:
    state = Path(repo) / ".yose"
    ledger = usage.read(state / usage.LEDGER)
    rows: list[TrialRow] = []
    source = _TrialSource(state, ledger, versions or {})
    for case_json in sorted((state / "cases").glob("*/case.json")):
        case = json.loads(case_json.read_text(encoding="utf-8"))
        for result_file in sorted((case_json.parent / "trials").glob("*.result.json")):
            if not result_file.name.removesuffix(".result.json").isdecimal():
                continue
            result = json.loads(result_file.read_text(encoding="utf-8"))
            rows.append(_row(source, case, result, file=result_file))
    return rows


@dataclass(frozen=True, slots=True)
class _TrialSource:
    state: Path
    ledger: list[usage.Row]
    versions: Mapping[str, str]


def _row(source: _TrialSource, case: dict[str, object], result: dict[str, object], *, file: Path) -> TrialRow:
    run_id = str(result["run_id"])
    start, end = _run_span(source.state / "events" / f"{run_id}.jsonl")
    mine = [r for r in source.ledger if r.get("run") == run_id]
    path = str(start.get("workflow") or "") if start else ""
    name = Path(path).name if path else UNKNOWN
    version = source.versions.get(path) or source.versions.get(name) or (workflow_version(Path(path)) if path else UNKNOWN)
    score_file = file.with_name(file.name.replace(".result.json", ".score.json"))
    verdict = json.loads(score_file.read_text(encoding="utf-8")).get("pass") if score_file.is_file() else None
    passed = bool(verdict) if verdict is not None else (str(result.get("state")) == "done" if result.get("state") else None)
    counts = {key: _sum(mine, key) for key in (*_COUNTS, "cost_usd")}
    began, ended = _at(start), _at(end)
    wall = ended - began if began is not None and ended is not None else None
    return TrialRow(
        run_id=run_id,
        case=str(case["id"]),
        trial=int(str(result["trial"])),
        workflow=name,
        workflow_version=version,
        state=str(result.get("state", "")),
        passed=passed,
        scored=verdict is not None,
        models=tuple(sorted({str(r.get("model")) for r in mine if r.get("model")})),
        licenses=tuple(sorted({str(r.get("license")) for r in mine if r.get("license")})),
        launches=len(mine),
        input=_int(counts["input"]),
        cached=_int(counts["cached"]),
        output=_int(counts["output"]),
        cost_usd=counts["cost_usd"],
        wall_s=wall,
        started_at=began,
        agent_s=_sum(mine, "seconds"),
        failed_node=str(result.get("failed_node") or ""),
        base=str(case["base"]),
        task_sha=hashlib.sha256(str(case["task"]).encode()).hexdigest()[:12],
    )


def _at(line: dict[str, object] | None) -> float | None:
    value = line.get("at") if line else None
    return float(value) if isinstance(value, (int, float)) else None


def _run_span(path: Path) -> tuple[dict[str, object] | None, dict[str, object] | None]:
    start = end = None
    if path.is_file():
        for text in path.read_text(encoding="utf-8").splitlines():
            try:
                line = json.loads(text)
            except ValueError:
                continue
            if isinstance(line, dict) and line.get("type") == "run":
                if line.get("state") == "start" and start is None:
                    start = line
                elif line.get("state") == "end":
                    end = line
    return start, end


def _sum(rows: list[usage.Row], key: str) -> float | None:
    values = [r.get(key) for r in rows]
    known = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return float(sum(known)) if values and len(known) == len(values) else None


def _int(value: float | None) -> int | None:
    return None if value is None else int(value)


def store_uri(repo: Path, store: str = DEFAULT_STORE) -> str:
    return store or f"sqlite:///{(Path(repo).resolve() / '.yose' / 'mlflow.db').as_posix()}"


def export(rows: list[TrialRow], *, store: str = DEFAULT_STORE, experiment: str = "yose") -> dict[str, int]:
    for name in ("MLFLOW_DISABLE_TELEMETRY", "DO_NOT_TRACK"):
        os.environ.setdefault(name, "true")
    import mlflow
    from mlflow import MlflowClient

    mlflow.set_tracking_uri(store)
    client = MlflowClient(tracking_uri=store)
    found = client.get_experiment_by_name(experiment)
    exp_id = found.experiment_id if found else client.create_experiment(experiment)
    made = updated = 0
    for row in rows:
        old = client.search_runs([exp_id], f"tags.`yose.run_id` = '{row.run_id}'", max_results=1)
        if old:
            run_id, updated = old[0].info.run_id, updated + 1
        else:
            run_id, made = (
                client.create_run(exp_id, run_name=f"{row.workflow_version[:8]} {row.case} t{row.trial:03d}").info.run_id,
                made + 1,
            )
        _log(client, run_id, row)

        begun = client.get_run(run_id).info.start_time
        ended = None if row.wall_s is None else begun + int(row.wall_s * 1000)
        client.set_terminated(run_id, "FINISHED" if row.state in {"done", "failed"} else "KILLED", end_time=ended)
    return {"made": made, "updated": updated}


def _log(client: MlflowClient, run_id: str, row: TrialRow) -> None:
    from mlflow.entities import Metric, Param, RunTag

    params = {
        "workflow_version": row.workflow_version,
        "workflow": row.workflow,
        "case": row.case,
        "trial": str(row.trial),
        "model": ",".join(row.models) or UNKNOWN,
        "license": ",".join(row.licenses) or UNKNOWN,
        "base": row.base,
        "task_sha": row.task_sha,
    }
    metrics = {
        "passed": None if row.passed is None else float(row.passed),
        "input_tokens": row.input,
        "cached_tokens": row.cached,
        "output_tokens": row.output,
        "cost_usd": row.cost_usd,
        "wall_s": row.wall_s,
        "agent_s": row.agent_s,
        "launches": float(row.launches),
    }
    tags = {
        "yose.run_id": row.run_id,
        "yose.started_at": "" if row.started_at is None else datetime.fromtimestamp(row.started_at, tz=UTC).isoformat(),
        "state": row.state,
        "failed_node": row.failed_node,
        "cost_known": str(row.cost_usd is not None).lower(),
        "scored_by": "score_file" if row.scored else "state",
    }
    client.log_batch(
        run_id,
        metrics=[Metric(k, float(v), 0, 0) for k, v in metrics.items() if v is not None],
        params=list(starmap(Param, params.items())),
        tags=list(starmap(RunTag, tags.items())),
    )
