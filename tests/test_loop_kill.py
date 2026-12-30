"""The loop killed at every stage, with real processes: real git, real slots, the real runner, a fake ``claude`` on PATH.

Each test ends with the same questions: is every ticket closed once, did every finished node do its work once, did two runs of
one ticket ever overlap, and is any process left behind.
"""

from __future__ import annotations

import contextlib
import json
import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from any_lease import Leases
from stream_proc import proctable

from yosefactory.loop import LocalTracker, request_stop
from yosefactory.loop.__main__ import status
from yosefactory.loop.faults import POINTS

if TYPE_CHECKING:
    from collections.abc import Generator

ENV = {
    **{k: v for k, v in os.environ.items() if k in ("PATH", "HOME")},
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}
WORKFLOW = """\
schema: factory.workflow/2
name: looped
version: 1
nodes:
  - id: prepare
    kind: tool
    exec: shell
    argv: [bash, -c, "cd {slot}/../../../.git/objects && echo \\"$(date +%s%N) $(cat names/{run}) prepare\\" >> effects"]
  - id: implement
    kind: agent
    exec: prompt
    prompt: prompts/implement.md
    depends_on: [prepare]
    timeout_s: 600
  - id: commit
    kind: tool
    exec: shell
    depends_on: [implement]
    argv: [bash, -c, "git checkout -q -B yose/{run} && \
cd {slot}/../../../.git/objects && echo \\"$(date +%s%N) $(cat names/{run}) commit\\" >> effects"]
"""
# The fake agent: says which ticket it works on, refuses to overlap with another run of the same ticket, and can be slow, fail or hang.
CLAUDE = """\
#!{python}
import fcntl, json, re, sys, time
root = {root!r}
name = re.search(r"## Task\\n(\\S+)", sys.stdin.read()).group(1)
def say(what):
    with open(root + "/effects.txt", "a") as out:
        out.write(f"{{time.time_ns()}} {{name}} {{what}}\\n")
lock = open(root + "/agent-" + name + ".lock", "w")
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    say("OVERLAP")
    sys.exit(9)
say("implement-start")
try:
    time.sleep(float(open(root + "/agent_sleep").read()))
except OSError:
    pass
if name.startswith("hang"):
    time.sleep(600)
if name.startswith("fail"):
    print("cannot do it", file=sys.stderr)
    sys.exit(3)
say("implement-end")
print(json.dumps({{"type": "result", "result": "did it", "session_id": "s1", "is_error": False, "num_turns": 1,
                  "usage": {{"input_tokens": 1, "output_tokens": 1}}}}))
"""
SETTINGS = """\
tick_s = 0.05
poll_s = 0.05
spawn_grace_s = 1.5
kill_grace_s = 2
backoff_s = 0.1
renew_s = 0.5
"""


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True, env=ENV).stdout.strip()


class Rig:
    def __init__(self, tmp_path: Path, settings: str = "") -> None:
        origin = tmp_path / "origin"
        origin.mkdir()
        _git(origin, "init", "-q", "-b", "main")
        _git(origin, "commit", "-q", "--allow-empty", "-m", "first")
        (tmp_path / "prompts").mkdir()  # a workflow's prompts sit beside its file
        (tmp_path / "prompts" / "implement.md").write_text("Implement the task.\n", encoding="utf-8")
        _git(tmp_path, "clone", "-q", str(origin), "repo")
        self.repo = tmp_path / "repo"
        self.workflow = tmp_path / "w.yaml"
        self.workflow.write_text(WORKFLOW, encoding="utf-8")
        (self.repo / ".yose").mkdir()
        (self.repo / ".yose" / "loop.toml").write_text(SETTINGS + settings, encoding="utf-8")
        (self.repo / ".git" / "objects" / "names").mkdir()  # a sandboxed step reads and writes here, not the checkout
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (bin_dir / "claude").write_text(CLAUDE.format(python=sys.executable, root=str(self.repo)), encoding="utf-8")
        (bin_dir / "claude").chmod(0o755)
        self.env = {**ENV, "PATH": f"{bin_dir}{os.pathsep}{Path(sys.executable).parent}{os.pathsep}{ENV['PATH']}"}
        self.tracker = LocalTracker(self.repo / ".yose" / "tickets.json")
        self.started: list[subprocess.Popen[str]] = []

    def add(self, *names: str) -> list[str]:
        ids = [self.tracker.add(name, acceptance="it works") for name in names]
        for task_id, name in zip(ids, names, strict=True):
            (self.repo / ".git" / "objects" / "names" / f"{task_id}-1").write_text(
                name, encoding="utf-8"
            )  # run id -> ticket name, for the shell nodes
        return ids

    def slow(self, seconds: float) -> None:
        (self.repo / "agent_sleep").write_text(str(seconds), encoding="utf-8")

    def start(self, *, once: bool = True, die_at: str = "") -> subprocess.Popen[str]:
        argv = [sys.executable, "-m", "yosefactory.loop", "run", "--no-ui", "--repo", str(self.repo), "--workflow", str(self.workflow)]
        env = {**self.env, "YOSE_LOOP_DIE_AT": die_at} if die_at else self.env
        loop = subprocess.Popen(
            [*argv, "--once"] if once else argv, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
        )
        self.started.append(loop)
        return loop

    def run(self, *, die_at: str = "", timeout: float = 120) -> tuple[int, str, str]:
        loop = self.start(die_at=die_at)
        out, err = loop.communicate(timeout=timeout)
        return loop.returncode, out, err

    def effects(self) -> list[str]:
        files = (self.repo / "effects.txt", self.repo / ".git" / "objects" / "effects")  # the agent's lines and the shell steps'
        lines = [line for path in files if path.exists() for line in path.read_text(encoding="utf-8").split("\n")[:-1]]
        return [line.split(" ", 1)[1] for line in sorted(lines, key=lambda line: int(line.split(" ", 1)[0]))]

    def wait_for(self, effect: str, timeout: float = 60) -> None:
        deadline = time.monotonic() + timeout
        while effect not in self.effects():
            assert time.monotonic() < deadline, (effect, self.effects())
            time.sleep(0.02)

    def run_pids(self) -> list[int]:
        """The live run processes, found the way the loop finds them: by the holder of each run's lock."""
        leases = Leases(self.repo / ".yose" / "leases")
        probes = [leases.probe_claim(f"run/{row['run_id']}") for row in self.rows()]
        return [p.holder.pid for p in probes if p.held and p.holder is not None]

    def rows(self) -> list[dict[str, object]]:
        tickets = status(self.repo)["tickets"]
        assert isinstance(tickets, list)
        return tickets

    def states(self) -> dict[str, str]:
        return {str(r["ticket"]): str(r["state"]) for r in self.rows()}

    def kill_everything(self) -> None:
        """What a power cut does: the loop and every run die at the same instant, with no chance to write anything."""
        pids = self.run_pids()
        doomed = {p.pid for pid in pids for p in proctable.descendants(pid)} | set(pids)  # the agent sits in a session of its own
        for loop in self.started:
            if loop.poll() is None:
                loop.kill()
                loop.wait()
        for pid in doomed:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        self.reap()

    def reap(self) -> None:
        for loop in self.started:
            if loop.poll() is not None and loop.stdout is not None and not loop.stdout.closed:
                loop.communicate()
        deadline = time.monotonic() + 10
        while self.run_pids() and time.monotonic() < deadline:
            time.sleep(0.02)

    def settled(self, names: list[str], ids: list[str]) -> None:
        """Every ticket closed once, each node's work done once per ticket, no overlap, nothing alive."""
        effects = self.effects()
        assert "OVERLAP" not in " ".join(effects), effects
        for name in names:
            for what in ("prepare", "implement-end", "commit"):
                assert effects.count(f"{name} {what}") == 1, (name, what, effects)
        assert self.states() == dict.fromkeys(ids, "done")
        assert all(h.closed for h in self.tracker.tasks("factory"))
        assert self.run_pids() == []
        assert status(self.repo)["loop"] == "not running"


@pytest.fixture
def rig(tmp_path: Path) -> Generator[Rig]:
    made = Rig(tmp_path)
    try:
        yield made
    finally:
        made.kill_everything()


def test_two_tickets_run_one_after_the_other_and_the_loop_ends_idle(rig: Rig) -> None:
    ids = rig.add("alpha", "beta")
    code, out, err = rig.run()
    assert code == 0, err
    assert json.loads(out) == {"ended": "idle"}
    rig.settled(["alpha", "beta"], ids)
    assert rig.effects()[:3] == ["alpha prepare", "alpha implement-start", "alpha implement-end"]  # in the tracker's order


DONE_POINTS = [p for p in POINTS if p not in ("park.released", "wait.before")]


@pytest.mark.parametrize("stage", DONE_POINTS)
def test_a_loop_killed_at_any_stage_goes_on_and_does_no_work_twice(rig: Rig, stage: str) -> None:
    ids = rig.add("alpha", "beta")
    code, _, err = rig.run(die_at=stage)
    assert code == 70, (stage, err)  # it really died there
    code, _, err = rig.run()
    assert code == 0, err
    rig.settled(["alpha", "beta"], ids)
    assert rig.effects().count("alpha implement-start") == 1  # the run the dead loop left alive was adopted, not started again


@pytest.mark.parametrize("stage", ["launch.after-spawn", "finish.before"])
def test_a_loop_killed_twice_in_a_row_at_the_same_stage_still_ends(rig: Rig, stage: str) -> None:
    ids = rig.add("alpha", "beta")
    for _ in range(4):
        code, _, _ = rig.run(die_at=stage)
        if code == 0:
            break
        assert code == 70
    code, _, err = rig.run()
    assert code == 0, err
    rig.settled(["alpha", "beta"], ids)


def test_a_power_cut_in_the_middle_of_the_agent_redoes_only_the_node_that_was_cut(rig: Rig) -> None:
    ids = rig.add("alpha")
    rig.slow(30)
    rig.start(once=False)
    rig.wait_for("alpha implement-start")
    rig.kill_everything()
    rig.slow(0)
    code, _, err = rig.run()
    assert code == 0, err
    rig.settled(["alpha"], ids)
    assert rig.effects().count("alpha implement-start") == 2  # the cut node ran again; prepare, finished before the cut, did not
    assert rig.rows()[0]["crashes"] == 1


def test_an_agent_that_dies_is_started_again_by_the_loop_that_watched_it(rig: Rig) -> None:
    ids = rig.add("alpha")
    rig.slow(30)
    loop = rig.start()
    rig.wait_for("alpha implement-start")
    rig.slow(0)
    time.sleep(1)  # the agent is noted within a fraction of a second of its start; one orphaned sooner would be missed
    (wrapper,) = rig.run_pids()
    run = next(p for p in proctable.descendants(wrapper) if p.ppid == wrapper)
    os.kill(run.pid, signal.SIGKILL)  # the runner dies (as when the system runs out of memory); its agent, in its own session, lives
    _, err = loop.communicate(timeout=120)
    assert loop.returncode == 0, err
    rig.settled(["alpha"], ids)
    assert rig.rows()[0]["crashes"] == 1


def test_a_stop_ends_the_runs_and_the_next_start_resumes_them(rig: Rig) -> None:
    ids = rig.add("alpha")
    rig.slow(30)
    loop = rig.start(once=False)
    rig.wait_for("alpha implement-start")
    request_stop(rig.repo)
    out, err = loop.communicate(timeout=30)
    assert json.loads(out) == {"ended": "stopped"}, err
    assert rig.run_pids() == []  # nothing left running in the slot
    row = rig.rows()[0]
    assert (row["state"], row["wait"], row["crashes"]) == ("queued", "stopped", 0)  # a stop is not a crash
    rig.slow(0)
    code, _, err = rig.run()
    assert code == 0, err
    rig.settled(["alpha"], ids)


def test_sigterm_stops_like_a_stop_request(rig: Rig) -> None:
    rig.add("alpha")
    rig.slow(30)
    loop = rig.start(once=False)
    rig.wait_for("alpha implement-start")
    loop.terminate()
    out, _ = loop.communicate(timeout=30)
    assert json.loads(out) == {"ended": "stopped"}
    assert rig.run_pids() == []
    assert rig.states() == {"t-1": "queued"}


def test_a_drain_lets_the_running_ticket_finish_and_starts_no_other(rig: Rig) -> None:
    rig.add("alpha", "beta")
    rig.slow(1.5)
    loop = rig.start(once=False)
    rig.wait_for("alpha implement-start")
    request_stop(rig.repo, "drain")
    out, err = loop.communicate(timeout=60)
    assert json.loads(out) == {"ended": "drained"}, err
    assert rig.states() == {"t-1": "done"}
    assert "beta prepare" not in rig.effects()


def test_a_second_loop_in_the_same_repo_refuses_to_start(rig: Rig) -> None:
    rig.add("alpha")
    rig.slow(30)
    rig.start(once=False)
    rig.wait_for("alpha implement-start")
    code, _, err = rig.run()
    assert code == 75
    assert "already runs" in err
    assert rig.effects().count("alpha implement-start") == 1


def test_a_ticket_that_fails_is_parked_with_the_reason_and_never_started_again_until_its_text_changes(rig: Rig) -> None:
    rig.add("fail-one")
    code, _, err = rig.run()
    assert code == 0, err
    assert rig.states() == {"t-1": "parked"}
    assert "failed at implement" in str(rig.rows()[0]["note"])
    assert any("yose stopped working on this" in n for n in rig.tracker.notes("t-1"))
    assert [h.id for h in rig.tracker.ready("factory")] == ["t-1"]  # given back: a person can see nobody works on it
    before = rig.effects()
    code, _, _ = rig.run()
    assert code == 0
    assert rig.effects() == before  # ready in the tracker, and still not started: no loop of failures
    (rig.repo / ".git" / "objects" / "names" / "t-1-2").write_text("fixed", encoding="utf-8")
    rig.tracker.edit("t-1", title="fixed")
    code, _, err = rig.run()
    assert code == 0, err
    assert rig.states() == {"t-1": "done"}
    assert rig.rows()[0]["run_id"] == "t-1-2"  # new text is a new run


def test_a_loop_killed_while_parking_parks_once_more_and_does_not_run_the_ticket_again(rig: Rig) -> None:
    rig.add("fail-one")
    code, _, _ = rig.run(die_at="park.released")
    assert code == 70
    code, _, err = rig.run()
    assert code == 0, err
    assert rig.states() == {"t-1": "parked"}
    assert rig.effects().count("fail-one implement-start") == 2  # one run: an agent that dies gets one more launch inside its node


def test_an_agent_that_hangs_is_stopped_and_after_two_tries_the_ticket_is_parked(tmp_path: Path) -> None:
    rig = Rig(tmp_path, "max_run_s = 4\nmax_crashes = 2\n")
    try:
        rig.add("hang-forever")
        code, _, err = rig.run()
        assert code == 0, err
        row = rig.rows()[0]
        assert (row["state"], row["crashes"]) == ("parked", 2)
        assert "ran longer than 4s" in str(row["note"])
        assert rig.effects().count("hang-forever implement-start") >= 1
        assert rig.run_pids() == []
        alive = subprocess.run(("pgrep", "-f", str(tmp_path / "bin" / "claude")), capture_output=True, text=True, check=False).stdout
        assert alive.strip() == "", alive  # the hung agent itself is gone, not only the process that started it
    finally:
        rig.kill_everything()


@pytest.mark.parametrize("seed", range(4))
def test_a_loop_killed_at_random_moments_again_and_again_still_does_every_ticket_once(rig: Rig, seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311
    names = ["alpha", "beta", "gamma"]
    ids = rig.add(*names)
    rig.slow(0.3)
    for _ in range(12):
        loop = rig.start()
        try:
            loop.communicate(timeout=rng.uniform(0.2, 2.5))
        except subprocess.TimeoutExpired:
            loop.kill()  # only the loop dies; its runs live on and the next loop must adopt them
            loop.communicate()
        else:
            break
    code, _, err = rig.run()
    assert code == 0, err
    rig.settled(names, ids)
    for name in names:
        assert rig.effects().count(f"{name} implement-start") == 1


@pytest.mark.parametrize("seed", range(3))
def test_power_cuts_at_random_moments_never_redo_a_finished_node_or_close_a_ticket_twice(rig: Rig, seed: int) -> None:
    rng = random.Random(100 + seed)  # noqa: S311
    names = ["alpha", "beta"]
    ids = rig.add(*names)
    rig.slow(0.4)
    (rig.repo / ".yose" / "loop.toml").write_text(SETTINGS + "max_crashes = 50\n", encoding="utf-8")  # a power cut counts as a dead launch
    for _ in range(6):
        loop = rig.start()
        try:
            loop.communicate(timeout=rng.uniform(0.5, 3.0))
        except subprocess.TimeoutExpired:
            rig.kill_everything()
        else:
            break
    try:
        code, _, err = rig.run(timeout=60)
    except subprocess.TimeoutExpired:
        logs = [f.read_text(encoding="utf-8")[-3000:] for f in (rig.repo / ".yose" / "loop" / "runs").glob("*/out.log")]
        raise AssertionError((rig.rows(), rig.effects(), logs)) from None
    assert code == 0, err
    effects = rig.effects()
    assert "OVERLAP" not in " ".join(effects)
    assert rig.states() == dict.fromkeys(ids, "done"), (rig.rows(), effects)
    for name in names:
        assert effects.count(f"{name} implement-end") <= effects.count(f"{name} implement-start")
        assert effects.count(f"{name} commit") >= 1
    assert rig.run_pids() == []
