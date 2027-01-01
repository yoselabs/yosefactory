from __future__ import annotations

import json
import shutil
from pathlib import Path

from any_slot import Config, Pool
from any_slot.fakes import Script

from tests.serve.test_outcomes import _failed, _need_ids
from tests.test_serve_model import Clock, _model, object_dict
from yosefactory.feature.gitrun import git
from yosefactory.serve.adapters import feature_pool

TOOLS = str(Path(shutil.which("git") or "/usr/bin/git").parent)


def _repo(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / ".gitignore").write_text(".venv/\n.yose/\n", encoding="utf-8")
    (repo / "deps.txt").write_text("a\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    return repo, {"PATH": TOOLS, "HOME": str(tmp_path)}


def test_the_feature_pool_is_read_with_the_same_inputs_it_was_prepared_with(tmp_path: Path) -> None:
    repo, env = _repo(tmp_path)
    state = repo / ".yose" / "feature"
    pool = Pool(repo, Script(), env, Config(root=state / "slots", state=state / "slot-state", min_free_gb=0.0))
    slot = pool.acquire("run-1", git(repo, "rev-parse", "HEAD").stdout.strip(), ticket="T1")
    slot.finish()
    rows, saved = feature_pool(repo, ("deps.txt",), env)
    assert [(r.name, r.state) for r in rows()] == [("feature/slot-1", "free")]
    assert saved() == frozenset()


def test_a_run_the_ordinary_loop_parked_is_parked_not_waiting_for_the_owner(tmp_path: Path) -> None:
    clock = Clock()
    _failed(tmp_path, clock, "t-2-1", "Remove the stale xfail")
    loop = tmp_path / ".yose" / "loop"
    loop.mkdir(parents=True)
    (loop / "status.json").write_text(json.dumps({"tickets": [{"ticket": "t-2", "state": "parked", "run_id": "t-2-1"}]}), encoding="utf-8")
    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    assert object_dict(object_dict(snap["runs"])["t-2-1"])["state"] == "parked"
    assert _need_ids(snap) == []
