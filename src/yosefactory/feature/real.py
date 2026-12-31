from __future__ import annotations

import os
import subprocess
import tomllib
from typing import TYPE_CHECKING

from any_slot import CommandPreparer, Config, Pool

from yosefactory import git_env
from yosefactory.feature.agent_ask import ClaudeAsk, ClaudeWorker
from yosefactory.feature.controller import World
from yosefactory.feature.slot_builder import SlotBuilder
from yosefactory.feature.stand_ins import CommandProver, GitIntegrator, JsonTracker

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from yosefactory.feature.ports import Item
    from yosefactory.feature.record import Record

__all__ = ["Settings", "build_world", "settings_for", "worker_prompt"]

_TAIL = 3000
_CHECK_TIMEOUT_S = 3600.0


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

    def number(self, key: str, default: int) -> int:
        value = self.table.get(key, default)
        return value if isinstance(value, int) and not isinstance(value, bool) else default


def settings_for(repo: Path) -> Settings:
    path = repo / "yose.toml"
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    table = raw.get("feature", {})
    return Settings(table if isinstance(table, dict) else {})


def worker_prompt(item: Item, notes: Sequence[str]) -> str:
    earlier = "\n".join(f"- {n}" for n in notes)
    retry = f"\nEarlier attempts failed; their reports:\n{earlier}\nFix the cause; do not repeat the attempt.\n" if notes else ""
    return (
        f"Task {item.key}: {item.title}\n\n{item.body}\n\nAcceptance:\n{item.acceptance}\n{retry}\n"
        "Work only inside this checkout. Follow AGENTS.md, write the tests that prove the acceptance first, keep every check green, "
        "and leave your changes uncommitted; the factory commits them."
    )


def _agent(item: Item, path: Path, notes: Sequence[str]) -> float:
    worker = ClaudeWorker(path)
    worker("implement", worker_prompt(item, notes))
    return worker.spent_usd


def _check(argv: Sequence[str]) -> Callable[[Path], tuple[bool, str]]:
    def run(tree: Path) -> tuple[bool, str]:
        done = subprocess.run(argv, cwd=tree, env=git_env.for_repo(), capture_output=True, text=True, check=False, timeout=_CHECK_TIMEOUT_S)
        return done.returncode == 0, (done.stdout + done.stderr)[-_TAIL:]

    return run


def build_world(repo: Path, record: Record, environ: Mapping[str, str] | None = None) -> World:
    env = dict(os.environ if environ is None else environ)
    cfg = settings_for(repo)
    state = repo / ".yose" / "feature"
    preparer = CommandPreparer(
        prepare_argv=cfg.argv("prepare", ("just", "bootstrap")),
        ready_argv=cfg.argv("ready", ("true",)),
        inputs=cfg.argv("inputs", ("uv.lock",)),
    )
    pool = Pool(repo, preparer, env, Config(max_slots=cfg.number("slots", 2)))
    return World(
        record,
        JsonTracker(state / "tracker.json"),
        SlotBuilder(state / "runs.json", repo, _agent, pool, record.feature),
        GitIntegrator(repo, state / "integrate", _check(cfg.argv("quick", ("just", "lint"))), _check(cfg.argv("full", ("just", "check")))),
        CommandProver(repo, state / "evidence"),
        None,
        ClaudeAsk(repo),
        cfg.number("slots", 2),
    )
