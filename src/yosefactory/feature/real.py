from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from any_slot import Config, Pool
from any_tracker.beads import BeadsTracker
from beads_client import Bd

from yosefactory.feature.basis import BaseUnreadableError, tracking
from yosefactory.feature.binding import Guard
from yosefactory.feature.building.boxed import BoxedPreparer, boxed_run
from yosefactory.feature.building.looping import Where, holder, make_loop
from yosefactory.feature.building.runner_builder import DEFAULT_RUN_BUDGET_USD, RunnerBuilder, Wiring
from yosefactory.feature.cap import Capped
from yosefactory.feature.controller import DEFAULT_FEATURE_CAP_USD, World
from yosefactory.feature.land import BoxedLandChecks, Land
from yosefactory.feature.ports import Tasks
from yosefactory.feature.proof import TEST_COMMAND, AnyProver, BoxedProofRunner
from yosefactory.feature.publish import Publisher, enabled_on
from yosefactory.feature.reviewer import REVIEW_BUDGET_USD, Reviewer
from yosefactory.feature.shaping.agent_ask import ClaudeAsk
from yosefactory.feature.trusted import setting_on
from yosefactory.loop.procs import Procs
from yosefactory.serve.intents import Inbox

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from yosefactory.feature.publish import Gh
    from yosefactory.feature.record import Record

__all__ = ["DEFAULT_CAP_USD", "Settings", "build_world", "reviewer_for", "settings_for"]

DEFAULT_CAP_USD = 8
_CHECK_TIMEOUT_S = 3600.0
_GH_TIMEOUT_S = 120.0
_PREPARE_TIMEOUT_S = 1800.0
_WORKFLOW = "subtask"


class Settings:
    def __init__(self, table: Mapping[str, object]) -> None:
        self.table = table

    def argv(self, key: str, default: Sequence[str]) -> tuple[str, ...]:
        value = self.table.get(key, default)
        if isinstance(value, list):
            members: list[object] = value
            words = [v for v in members if isinstance(v, str) and v]
            if words and len(words) == len(members):
                return tuple(words)
        return tuple(default)

    def text(self, key: str, default: str = "") -> str:
        value = self.table.get(key, default)
        return value if isinstance(value, str) else default

    def amount(self, key: str, default: float) -> float:
        value = self.table.get(key, default)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default

    def number(self, key: str, default: int) -> int:
        value = self.table.get(key, default)
        return value if isinstance(value, int) and not isinstance(value, bool) else default


def settings_for(repo: Path) -> Settings:
    path = repo / "yose.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    table = raw.get("feature", {})
    return Settings(table if isinstance(table, dict) else {})


def build_world(repo: Path, record: Record, environ: Mapping[str, str] | None = None) -> World:
    env = dict(os.environ if environ is None else environ)
    cfg = settings_for(repo)
    state = repo / ".yose" / "feature"
    beads = BeadsTracker(Bd(holder(record.feature), cwd=str(repo), env=env))
    land = Land(state / "integrate", repo, BoxedLandChecks(boxed_run("check", _CHECK_TIMEOUT_S, env, repo)), env)
    land.base_from = cfg.text("base_from")
    preparer = BoxedPreparer(
        run=boxed_run("tool", _PREPARE_TIMEOUT_S, env),
        prepare_argv=cfg.argv("prepare", ("just", "bootstrap")),
        ready_argv=cfg.argv("ready", ("true",)),
        inputs=cfg.argv("inputs", ("uv.lock",)),
    )
    slots = cfg.number("slots", 2)
    meter = ClaudeAsk(repo)
    pool = Pool(repo, preparer, env, Config(root=state / "slots", state=state / "slot-state", max_slots=slots))
    procs = Procs(state / "runs", state / "leases", state / "events")
    workflow = repo / "workflows" / f"{_WORKFLOW}.yaml"
    wiring = Wiring(
        state / "builds.json",
        repo,
        workflow if workflow.is_file() else _packaged(),
        record.feature,
        run_budget_usd=cfg.amount("run_budget_usd", DEFAULT_RUN_BUDGET_USD),
        answered=lambda run: any(i.kind in {"answer", "approve"} for i in Inbox(repo).pending(run)),
    )
    tasks = Tasks(beads, beads, beads)
    builder = RunnerBuilder(wiring, pool, procs)
    prover = _prover(repo, state, env, cfg, record)
    return World(
        record,
        tasks,
        make_loop(
            record,
            tasks,
            builder,
            land,
            Where(state / "loop" / record.feature, slots, repo=repo, guard=_guard(repo, state, env, record, prover.test_command)),
        ),
        builder,
        land,
        prover,
        None,
        Capped(meter, meter, record, float(cfg.number("cap_usd", DEFAULT_CAP_USD))),
        slots,
        cfg.amount("feature_cap_usd", DEFAULT_FEATURE_CAP_USD),
        publisher=Publisher(repo, _gh(env)) if enabled_on(repo, record.feature_json().base) else None,
        reviewer=_reviewer(repo, env, record, cfg),
    )


def _prover(repo: Path, state: Path, env: Mapping[str, str], cfg: Settings, record: Record) -> AnyProver:
    prover = AnyProver(repo, state / "evidence", state / "proof-scratch", BoxedProofRunner(env), _tracking_of(record))
    prover.test_command = cfg.argv("test_command", TEST_COMMAND)
    return prover


def _guard(repo: Path, state: Path, env: Mapping[str, str], record: Record, test_command: tuple[str, ...]) -> Guard:
    return Guard(repo, state / "guard-scratch", record.spec, boxed_run("check", _CHECK_TIMEOUT_S, env, repo), test_command)


def _reviewer(repo: Path, env: Mapping[str, str], record: Record, cfg: Settings) -> Reviewer | None:
    if not setting_on(repo, record.feature_json().base, "feature", "review"):
        return None
    return reviewer_for(repo, env, cfg)


def _tracking_of(record: Record) -> str:
    try:
        return tracking(record.feature_json().base)
    except BaseUnreadableError:
        return "origin/main"


def reviewer_for(repo: Path, env: Mapping[str, str], cfg: Settings, spawn: Callable[[Callable[[], None]], None] | None = None) -> Reviewer:
    meter = ClaudeAsk(repo, environ=env)
    meter.budget_usd = REVIEW_BUDGET_USD
    return Reviewer(repo, meter, cfg.amount("feature_cap_usd", DEFAULT_FEATURE_CAP_USD), spawn=spawn)


def _gh(env: Mapping[str, str]) -> Gh:
    def run(argv: Sequence[str], body: str) -> tuple[int, str]:
        try:
            done = subprocess.run(
                ("gh", *argv), input=body, capture_output=True, text=True, env=dict(env), timeout=_GH_TIMEOUT_S, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return 1, ""
        return done.returncode, done.stdout

    return run


def _packaged() -> Path:
    return Path(__file__).resolve().parents[3] / "workflows" / f"{_WORKFLOW}.yaml"
