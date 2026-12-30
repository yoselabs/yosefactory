"""A scripted run end to end: real git origin, real slot, real shell, a kill part way and a resume."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

ENV = {
    **{k: v for k, v in os.environ.items() if k in ("PATH", "HOME")},
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}
WORKFLOW = """\
schema: factory.workflow/2
name: scripted
version: 1
nodes:
  - id: change
    kind: tool
    exec: shell
    argv: [bash, -c, "echo changed > change.txt; mkdir -p .yose; echo ran >> {slot}/.yose/count.txt"]
  - id: wait
    kind: tool
    exec: shell
    depends_on: [change]
    argv: [bash, -c, "test -f {slot}/.yose/go || { touch {slot}/.yose/waiting; sleep 120; }"]
  - id: commit
    kind: tool
    exec: shell
    depends_on: [wait]
    argv: [bash, -c, "git checkout -B yose/{run} && git add change.txt && git commit -qm scripted"]
"""


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True, env=ENV).stdout.strip()


def _yose(repo: Path, workflow: Path, run_id: str) -> subprocess.Popen[str]:
    argv = (sys.executable, "-m", "yosefactory", "run", "--workflow", str(workflow), "--repo", str(repo), "--task", "t", "--run-id", run_id)
    return subprocess.Popen(argv, env=ENV, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)


def test_a_run_killed_in_the_middle_resumes_in_its_own_slot_without_redoing_the_change(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    repo = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), "repo")
    slot = repo / ".yose" / "slots" / "slot-1"
    signals = slot / ".yose"  # a step writes only inside its slot
    workflow = tmp_path / "w.yaml"
    workflow.write_text(WORKFLOW, encoding="utf-8")
    first = _yose(repo, workflow, "run-1")
    for _ in range(300):
        if (signals / "waiting").exists():
            break
        time.sleep(0.1)
    assert (signals / "waiting").exists(), first.communicate(timeout=5)
    os.killpg(first.pid, signal.SIGKILL)  # the whole run dies mid-node
    first.wait()
    for pipe in (first.stdout, first.stderr):
        if pipe:
            pipe.close()
    (signals / "go").write_text("", encoding="utf-8")
    second = _yose(repo, workflow, "run-1")
    out, err = second.communicate(timeout=120)
    assert second.returncode == 0, err
    result = json.loads(out)
    assert result["state"] == "done"
    assert [r[0] for r in result["ran"]] == ["wait", "commit"]  # change was read back from the journal
    assert (signals / "count.txt").read_text(encoding="utf-8").count("ran") == 1
    assert _git(slot, "log", "-1", "--format=%s") == "scripted"
    assert _git(slot, "rev-parse", "--abbrev-ref", "HEAD") == "yose/run-1"
