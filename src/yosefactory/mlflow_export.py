"""Send finished trials to a local MLflow, so runs of different workflow versions on the same cases can be put side by side.

MLflow is an optional viewer: nothing in the factory reads it, and the factory's own comparison (the winner rule) does not need it.
``collect`` reads what a repo already wrote (cases, trial records and results, the usage ledger, the run's event file) and needs no
MLflow. ``export`` is the only part that imports ``mlflow``, and only when called. The store is a local SQLite file by default; no
server, no account, no network. Exporting twice updates the runs it already made (one MLflow run per factory run id).

A trial is one MLflow run. Its params are what a comparison groups by (``workflow_version``, ``model``, ``case``); its metrics are
what it plots (``passed``, tokens, ``cost_usd``, ``wall_s``, ``launches``). An unknown count is left out, never logged as zero, and
the tag ``cost_known`` says so. The pass/fail of the hidden check is a file the scorer writes next to the trial,
``trials/NNN.score.json`` with ``{"pass": bool}``; without it ``passed`` follows the run's own state (``done``).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory import usage

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["DEFAULT_STORE", "TrialRow", "collect", "export", "store_uri", "workflow_version"]

DEFAULT_STORE = ""  # empty: a SQLite file at <repo>/.yose/mlflow.db
_COUNTS = ("input", "cached", "output")
UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class TrialRow:
    """Everything one finished trial puts in MLflow; ``None`` is unknown, not zero."""

    run_id: str
    case: str
    trial: int
    workflow: str  # the workflow file's name, as the run recorded it
    workflow_version: str
    state: str
    passed: bool | None
    scored: bool  # a score file said so, not just the run's state
    models: tuple[str, ...]
    licenses: tuple[str, ...]
    clis: tuple[str, ...]  # agent CLI versions the ledger saw
    launches: int
    input: int | None
    cached: int | None
    output: int | None
    cost_usd: float | None
    wall_s: float | None
    started_at: float | None  # epoch seconds, from the run's event file
    agent_s: float | None
    failed_node: str
    base: str
    task_sha: str
    lines: int | None = None  # changed lines, when the run recorded them
    params: dict[str, str] = field(default_factory=dict)  # extra params, logged as they are


def workflow_version(path: Path) -> str:
    """The plan digest of the workflow file (what the runner keys its journal by), or ``unknown`` when the file is gone."""
    if not path.is_file():
        return UNKNOWN
    import any_workflow  # noqa: PLC0415  # only needed here; keeps a plain ``collect`` light

    plan = any_workflow.compile_plan(any_workflow.load(path.read_text(encoding="utf-8")))
    return plan.digest[:12]


def collect(repo: Path, *, versions: Mapping[str, str] | None = None) -> list[TrialRow]:
    """One row per trial that has a result under ``<repo>/.yose/cases``.

    ``versions`` maps a workflow file's name or path to a version id, for a workflow that has moved or changed since the run; a name
    not in it is resolved from the path the run's event file recorded, and is ``unknown`` if that file is gone.
    """
    state = Path(repo) / ".yose"
    ledger = usage.read(state / usage.LEDGER)
    rows: list[TrialRow] = []
    for case_json in sorted((state / "cases").glob("*/case.json")):
        case = json.loads(case_json.read_text(encoding="utf-8"))
        for result_file in sorted((case_json.parent / "trials").glob("[0-9][0-9][0-9].result.json")):
            result = json.loads(result_file.read_text(encoding="utf-8"))
            rows.append(_row(state, ledger, case, result, file=result_file, versions=versions or {}))
    return rows


def collect_runs(runs: Path, *, versions: Mapping[str, str] | None = None) -> list[TrialRow]:
    """One row per ``<runs>/<arm>-<slug>/`` folder holding ``run.json`` and ``score.json`` (the experiment scorer's layout).

    The verdict is ``score.json``'s ``hidden.pass``. The arm names the workflow; ``versions`` maps an arm to a version id, else the
    version is ``<arm>@<first 7 of arms/../PR48-head.txt>`` when that file sits next to ``runs``, else the arm name. These runs carry
    no usage, so tokens and cost are unknown (never zero); wall time is the run's ``total_seconds``.
    """
    head = runs.parent / "arms" / "PR48-head.txt"
    tag = head.read_text(encoding="utf-8").split()[0][:7] if head.is_file() and head.read_text(encoding="utf-8").strip() else ""
    rows: list[TrialRow] = []
    for run_file in sorted(runs.glob("*/run.json")):
        run = json.loads(run_file.read_text(encoding="utf-8"))
        score_file = run_file.with_name("score.json")
        score = json.loads(score_file.read_text(encoding="utf-8")) if score_file.is_file() else {}
        verdict = _verdict(score)
        arm = str(run.get("arm", UNKNOWN))
        seconds, lines = run.get("total_seconds"), run.get("changed_lines")
        rows.append(
            TrialRow(
                run_id=str(run.get("trial", run_file.parent.name)),
                case=f"{run.get('repo', '')}/{run.get('slug', '')}",
                trial=1,
                workflow=arm,
                workflow_version=(versions or {}).get(arm) or (f"{arm}@{tag}" if tag else arm),
                state=str(run.get("state", "")),
                scored=verdict is not None,
                passed=None if verdict is None else bool(verdict),
                models=(),
                licenses=(),
                clis=(),
                launches=0,
                input=None,
                cached=None,
                output=None,
                cost_usd=None,
                wall_s=float(seconds) if isinstance(seconds, (int, float)) else None,
                started_at=None,
                agent_s=None,
                failed_node=str(run.get("failed_node") or ""),
                base=str(run.get("base", "")),
                task_sha="",
                lines=int(lines) if isinstance(lines, (int, float)) else None,
                params={
                    "failure_cause": str(run.get("failure_cause") or ""),
                    "stage_isolation": str(run.get("stage_isolation")),
                    "gate_ok": str(run.get("gate_ok")),
                },
            )
        )
    return rows


def _row(
    state: Path, ledger: list[usage.Row], case: dict[str, object], result: dict[str, object], *, file: Path, versions: Mapping[str, str]
) -> TrialRow:
    run_id = str(result["run_id"])
    start, end = _run_span(state / "events" / f"{run_id}.jsonl")
    mine = [r for r in ledger if r.get("run") == run_id]
    path = str(start.get("workflow") or "") if start else ""
    name = Path(path).name if path else UNKNOWN
    recorded = str((start or {}).get("version") or "")  # the library's id (<name>@<n>+<hex>), once runs record it
    if not recorded and "@" in str(result.get("workflow", "")):
        recorded = str(result["workflow"])
    version = versions.get(path) or versions.get(name) or recorded or (workflow_version(Path(path)) if path else UNKNOWN)
    score_file = file.with_name(file.name.replace(".result.json", ".score.json"))
    verdict = _verdict(json.loads(score_file.read_text(encoding="utf-8"))) if score_file.is_file() else None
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
        clis=tuple(sorted({str(r.get("cli")) for r in mine if r.get("cli")})),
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


def _verdict(score: dict[str, object]) -> object:
    """``{"pass": bool}``, or the scorer's ``{"hidden": {"pass": bool, ...}}``."""
    hidden = score.get("hidden")
    return hidden.get("pass") if isinstance(hidden, dict) else score.get("pass")


def _at(line: dict[str, object] | None) -> float | None:
    value = line.get("at") if line else None
    return float(value) if isinstance(value, (int, float)) else None


def _run_span(path: Path) -> tuple[dict[str, object] | None, dict[str, object] | None]:
    """The first ``run start`` line and the last ``run end`` line of a run's event file."""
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
    """The sum over every launch, or ``None`` when there is none or any launch left the count out."""
    values = [r.get(key) for r in rows]
    known = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return float(sum(known)) if values and len(known) == len(values) else None


def _int(value: float | None) -> int | None:
    return None if value is None else int(value)


def store_uri(repo: Path, store: str = DEFAULT_STORE) -> str:
    """``store`` as MLflow wants it; the default is a SQLite file in the repo's ``.yose``, never relative to the working folder."""
    return store or f"sqlite:///{(Path(repo).resolve() / '.yose' / 'mlflow.db').as_posix()}"


def export(rows: list[TrialRow], *, store: str = DEFAULT_STORE, experiment: str = "yose") -> dict[str, int]:
    """Write ``rows`` to the MLflow store at ``store`` (a ``sqlite:///`` URI, see
    ``store_uri``); returns how many runs were made or updated.

    One MLflow run per factory run id: a second export finds it by its ``yose.run_id`` tag and logs over it, so nothing duplicates.
    """
    for name in ("MLFLOW_DISABLE_TELEMETRY", "DO_NOT_TRACK"):  # everything stays local: MLflow would otherwise phone home
        os.environ.setdefault(name, "true")
    import mlflow  # noqa: PLC0415  # optional: the factory works without it
    from mlflow import MlflowClient  # noqa: PLC0415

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
                client.create_run(exp_id, run_name=f"{row.workflow_version[-8:]} {row.case} t{row.trial:03d}").info.run_id,
                made + 1,
            )
        _log(client, run_id, row)
        # MLflow stamps a run's start itself (at export), so the end is that plus the trial's own wall time: Duration then reads true.
        begun = client.get_run(run_id).info.start_time  # type: ignore[attr-defined]
        ended = None if row.wall_s is None else begun + int(row.wall_s * 1000)
        client.set_terminated(run_id, "FINISHED" if row.state in ("done", "failed") else "KILLED", end_time=ended)
    return {"made": made, "updated": updated}


def _log(client: object, run_id: str, row: TrialRow) -> None:
    from mlflow.entities import Metric, Param, RunTag  # noqa: PLC0415

    params = {
        "workflow_version": row.workflow_version,
        "workflow": row.workflow,
        "case": row.case,
        "trial": str(row.trial),
        "model": ",".join(row.models) or UNKNOWN,
        "license": ",".join(row.licenses) or UNKNOWN,
        "agent_cli": ",".join(row.clis) or UNKNOWN,
        "base": row.base,
        "task_sha": row.task_sha,
        **row.params,
    }
    metrics = {
        "passed": None if row.passed is None else float(row.passed),
        "input_tokens": row.input,
        "cached_tokens": row.cached,
        "output_tokens": row.output,
        "cost_usd": row.cost_usd,
        "wall_s": row.wall_s,
        "agent_s": row.agent_s,
        "launches": float(row.launches) if row.launches else None,
        "changed_lines": None if row.lines is None else float(row.lines),
    }
    tags = {
        "yose.run_id": row.run_id,
        "yose.started_at": "" if row.started_at is None else datetime.fromtimestamp(row.started_at, tz=UTC).isoformat(),
        "state": row.state,
        "failed_node": row.failed_node,
        "cost_known": str(row.cost_usd is not None).lower(),
        "scored_by": "score_file" if row.scored else "state",
    }
    client.log_batch(  # type: ignore[attr-defined]
        run_id,
        metrics=[Metric(k, float(v), 0, 0) for k, v in metrics.items() if v is not None],
        params=[Param(k, v) for k, v in params.items()],
        tags=[RunTag(k, v) for k, v in tags.items()],
    )
