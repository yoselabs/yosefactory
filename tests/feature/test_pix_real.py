from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

from any_land import CheckJob
from any_tracker import Item
from any_tracker.beads import BeadsTracker
from beads_client import Bd

from yosefactory.feature.building.boxed import boxed_run
from yosefactory.feature.gitrun import git
from yosefactory.feature.land import BoxedLandChecks
from yosefactory.feature.proof import BoxedProofRunner

if TYPE_CHECKING:
    from pathlib import Path


def _repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "t")
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "base")
    return path


def test_the_boxed_merge_check_runs_in_a_throwaway_repository_and_cannot_reach_the_integrators_clone(tmp_path: Path) -> None:
    root = tmp_path / "integrate"
    clone = root / "clone"
    clone.mkdir(parents=True)
    (clone / "config").write_text("kept\n", encoding="utf-8")
    throwaway = _repo(root / "check" / "f-abc")
    argv = (
        "sh",
        "-c",
        "test -f a.txt && cat ../../clone/config; echo X >> ../../clone/config; ls ../../clone; test ! -e ../../clone/config",
    )
    result = BoxedLandChecks(boxed_run("check", 60, os.environ)).run_job(CheckJob(throwaway, "quick", argv))
    assert result.ok, result.report
    assert (clone / "config").read_text(encoding="utf-8") == "kept\n"


def test_the_boxed_proof_runner_keeps_stderr_apart_and_writes_only_where_it_is_told(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    out = tmp_path / "out"
    out.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    env = {**os.environ, "EVIDENCE_OUT": str(out)}
    script = f'echo said; echo oops >&2; echo ok > "$EVIDENCE_OUT/made"; echo no > {elsewhere}/made; true'
    result = BoxedProofRunner(os.environ).run(("sh", "-c", script), repo, env, 60)
    assert result.exit == 0, result
    assert "said" in result.stdout
    assert "oops" not in result.stdout
    assert "oops" in result.stderr
    assert (out / "made").read_text(encoding="utf-8") == "ok\n"
    assert not (elsewhere / "made").exists()


def test_the_beads_tracker_orders_tasks_by_their_needs_on_a_throwaway_database(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "beads")
    env = {**os.environ, "HOME": str(tmp_path / "home")}
    (tmp_path / "home").mkdir()
    subprocess.run(("bd", "init", "--quiet", "--prefix", "tst", "--non-interactive"), cwd=repo, env=env, check=True, capture_output=True)
    tracker = BeadsTracker(Bd("pix-test", cwd=str(repo), env=env))
    label = ("feature:pix",)
    tracker.create(Item("pix", "the feature", acceptance="all built", labels=label))
    first = tracker.create(Item("pix/T1", "first", acceptance="done", labels=label, parent="pix"))
    second = tracker.create(Item("pix/T2", "second", acceptance="done", labels=label, parent="pix", needs=("pix/T1",)))
    assert {held.id for held in tracker.list(label[0])} >= {first}
    waiting = {held.id for held in tracker.ready(label[0])}
    assert first in waiting
    assert second not in waiting
    tracker.close(next(h for h in tracker.list(label[0]) if h.id == first), "built")
    assert second in {held.id for held in tracker.ready(label[0])}
