"""The loop's decisions, one pass at a time, with a fake launcher and a clock the test moves: no process is started."""

from __future__ import annotations

import itertools
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from yosefactory.loop import Config, LocalTracker, Loop, Store, load
from yosefactory.loop.child import _result
from yosefactory.loop.procs import Result, Seen
from yosefactory.loop.tracker import Claim, StaleError, TrackerError

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class Launcher:
    def __init__(self) -> None:
        self.live: set[str] = set()
        self.specs: dict[str, tuple[int, list[str]]] = {}
        self.results: dict[str, tuple[int, Result]] = {}
        self.spawned: list[tuple[str, int]] = []
        self.killed: list[str] = []
        self.asked: list[str] = []
        self.progress: dict[str, float] = {}

    def alive(self, run_id: str) -> bool:
        return run_id in self.live

    def prepare(self, run_id: str, launch: int, argv: Sequence[str]) -> None:
        self.specs[run_id] = (launch, list(argv))
        self.results.pop(run_id, None)

    def spawn(self, run_id: str) -> None:
        self.live.add(run_id)
        self.spawned.append((run_id, self.specs[run_id][0]))

    def seen(self, run_id: str, launch: int) -> Seen:
        result = self.results.get(run_id)
        return Seen(run_id in self.live, result[1] if result and result[0] == launch else None, progress_at=self.progress.get(run_id))

    def ask(self, run_id: str) -> None:
        self.asked.append(run_id)

    def kill(self, run_id: str, grace_s: float) -> None:
        if run_id in self.live:
            self.live.discard(run_id)
            self.killed.append(run_id)

    def end(self, run_id: str, state: str, **more: object) -> None:
        self.results[run_id] = (self.specs[run_id][0], Result(state, **more))  # type: ignore[arg-type]
        self.live.discard(run_id)


class Bench:
    def __init__(self, tmp_path: Path, **settings: object) -> None:
        self.now = [1000.0]
        self.tracker = LocalTracker(tmp_path / "tickets.json", clock=lambda: self.now[0])
        self.store = Store(tmp_path / "loop.sqlite")
        self.launcher = Launcher()
        self.config = replace(Config(workflow="w.yaml", holder="me", poll_s=0, renew_s=0), **settings)  # type: ignore[arg-type]
        self.asked: dict[str, list[tuple[str, str]]] = {}  # run id -> (kind, id) of what the owner asked through the UI
        self.loop = Loop(
            tmp_path,
            self.config,
            self.tracker,
            self.store,
            self.launcher,
            clock=lambda: self.now[0],
            intents=lambda run_id: self.asked.get(run_id, []),
        )

    def add(self, title: str) -> str:
        return self.tracker.add(title, acceptance="it works")

    def tick(self, after: float = 1.0) -> bool:
        self.now[0] += after
        return self.loop.tick()

    def state(self, ticket: str = "t-1") -> str:
        work = self.store.get(ticket)
        return work.state if work else "-"


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


def test_a_ready_ticket_is_claimed_run_and_closed(bench: Bench) -> None:
    bench.add("alpha")
    assert bench.tick() is False
    assert bench.launcher.spawned == [("t-1-1", 1)]
    argv = bench.launcher.specs["t-1-1"][1]
    assert "-I" in argv  # factory startup never imports code from the project checkout
    assert argv[argv.index("--task") + 1] == "alpha\n\nAcceptance: it works"
    assert argv[argv.index("--run-id") + 1] == "t-1-1"
    assert bench.tracker.ready("factory") == []  # claimed: no other worker takes it
    bench.launcher.end("t-1-1", "done")
    bench.tick()
    assert bench.state() == "done"
    assert bench.tracker.tasks("factory")[0].closed
    assert bench.tick() is True  # nothing held, nothing ready


def test_only_as_many_tickets_are_held_as_the_setting_allows(tmp_path: Path) -> None:
    bench = Bench(tmp_path, max_parallel=2)
    for name in ("a", "b", "c"):
        bench.add(name)
    bench.tick()
    assert [run for run, _ in bench.launcher.spawned] == ["t-1-1", "t-2-1"]
    bench.launcher.end("t-1-1", "done")
    bench.tick()
    assert [run for run, _ in bench.launcher.spawned] == ["t-1-1", "t-2-1", "t-3-1"]


def test_a_run_that_waits_for_quota_is_started_again_at_the_reset_and_no_new_ticket_joins_the_wait(bench: Bench) -> None:
    bench.add("alpha")
    bench.add("beta")
    bench.tick()
    bench.launcher.end("t-1-1", "waiting", wake_at=5000.0)
    bench.tick()
    work = bench.store.get("t-1")
    assert work is not None
    assert (work.state, work.wait, work.wake_at, work.crashes) == ("queued", "quota", 5000.0, 0)
    bench.tick(after=3000)
    assert bench.launcher.spawned == [("t-1-1", 1)]  # not yet, and beta was not started either
    bench.now[0] = 5000.0
    bench.loop.tick()
    assert bench.launcher.spawned == [("t-1-1", 1), ("t-1-1", 2)]  # the same run, so it resumes
    assert bench.tracker.ready("factory")[0].id == "t-2"


def test_the_claim_of_a_waiting_ticket_is_kept_alive(tmp_path: Path) -> None:
    bench = Bench(tmp_path, renew_s=60)
    bench.add("alpha")
    bench.tick()
    bench.launcher.end("t-1-1", "waiting", wake_at=1e9)
    for _ in range(40):  # ten hours, well past the tracker's 15 minute lease
        bench.tick(after=900 - 1)
    assert bench.tracker.ready("factory") == []
    assert bench.state() == "queued"


def test_a_launch_that_dies_is_started_again_after_a_growing_wait_and_then_the_ticket_is_parked(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    waits = []
    for _ in range(2):
        bench.launcher.live.clear()
        bench.tick(after=bench.config.spawn_grace_s)
        work = bench.store.get("t-1")
        assert work is not None
        assert work.wait == "backoff"
        assert work.wake_at is not None
        waits.append(work.wake_at - bench.now[0])
        bench.tick(after=waits[-1])
    assert waits == [30.0, 60.0]
    assert bench.launcher.spawned == [("t-1-1", 1), ("t-1-1", 2), ("t-1-1", 3)]
    bench.launcher.live.clear()
    bench.tick(after=bench.config.spawn_grace_s)
    assert bench.state() == "parked"
    assert "died without a result" in bench.tracker.notes("t-1")[0]
    for _ in range(5):
        bench.tick(after=10_000)
    assert len(bench.launcher.spawned) == 3  # parked is final: ready in the tracker again, never started again


def test_a_run_that_records_nothing_for_too_long_is_stopped(tmp_path: Path) -> None:
    bench = Bench(tmp_path, stall_s=100)
    bench.add("alpha")
    bench.tick()
    bench.launcher.progress["t-1-1"] = bench.now[0]
    bench.tick(after=99)
    assert bench.launcher.killed == []
    bench.launcher.progress["t-1-1"] = bench.now[0]  # it recorded something: the clock starts again
    bench.tick(after=99)
    assert bench.launcher.killed == []
    bench.tick(after=2)
    assert bench.launcher.killed == []  # silence alone never stops a live run: it is noted on the row
    work = bench.store.get("t-1")
    assert work is not None
    assert (work.state, work.crashes) == ("running", 0)
    assert work.note == "quiet: recorded nothing for 100s; alive, not stopped"
    bench.launcher.live.discard("t-1-1")  # the process is gone: that is a crash
    bench.tick(after=bench.config.spawn_grace_s + 1)
    assert bench.store.get("t-1").crashes == 1  # type: ignore[union-attr]


def test_a_quiet_run_is_still_stopped_by_the_longest_run_time(tmp_path: Path) -> None:
    bench = Bench(tmp_path, stall_s=100, max_run_s=1000)
    bench.add("alpha")
    bench.tick()
    bench.launcher.progress["t-1-1"] = bench.now[0]
    bench.tick(after=999)
    assert bench.launcher.killed == []
    bench.tick(after=2)
    assert bench.launcher.killed == ["t-1-1"]


def _git(repo: Path, *args: str) -> str:
    ident = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    return subprocess.run(["git", "-C", str(repo), *ident, *args], capture_output=True, text=True, check=True).stdout.strip()


def _repo_with_run_branch(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "a.txt").write_text("a\n")
    _git(tmp_path, "add", "a.txt")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "yose/t-1-1")
    for name in ("b.txt", "c.txt"):
        (tmp_path / name).write_text(name)
        _git(tmp_path, "add", name)
        _git(tmp_path, "commit", "-q", "-m", name)
    _git(tmp_path, "checkout", "-q", "main")
    (tmp_path / "other.txt").write_text("the base moved\n")
    _git(tmp_path, "add", "other.txt")
    _git(tmp_path, "commit", "-q", "-m", "other")


@pytest.mark.parametrize("how", ["merge", "squash", "not"])
def test_a_retry_of_a_run_whose_work_the_base_already_holds_is_not_launched(tmp_path: Path, how: str) -> None:
    _repo_with_run_branch(tmp_path)
    bench = Bench(tmp_path, base="main")
    bench.add("alpha")
    bench.tick()
    bench.launcher.end("t-1-1", "stopped")
    bench.tick()
    assert bench.state() == "parked"
    if how == "merge":
        _git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge", "yose/t-1-1")
    elif how == "squash":
        _git(tmp_path, "merge", "-q", "--squash", "yose/t-1-1")
        _git(tmp_path, "commit", "-q", "-m", "squashed")
    bench.asked["t-1-1"] = [("retry", "i1")]
    bench.tick()
    work = bench.store.get("t-1")
    assert work is not None
    if how == "not":
        assert len(bench.launcher.spawned) == 2
    else:
        assert len(bench.launcher.spawned) == 1
        assert (work.state, work.note) == ("parked", "already landed on main")


def test_a_run_that_records_no_events_is_only_stopped_by_the_longest_run_time(tmp_path: Path) -> None:
    bench = Bench(tmp_path, stall_s=100, max_run_s=1000)
    bench.add("alpha")
    bench.tick()
    bench.tick(after=999)
    assert bench.launcher.killed == []
    bench.tick(after=2)
    assert bench.launcher.killed == ["t-1-1"]


def test_a_ticket_someone_else_took_or_closed_stops_its_run(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    bench.tracker.release(Claim("t-1", "me"))
    bench.tracker.claim(bench.tracker.ready("factory")[0], "someone")
    bench.tick()
    assert bench.launcher.killed == ["t-1-1"]
    assert bench.state() == "lost"
    bench.tracker.release(Claim("t-1", "someone"))
    bench.tick()
    assert bench.launcher.spawned[-1] == ("t-1-1", 2)  # free again: the same run goes on


def test_three_parked_tickets_in_a_row_trip_the_loop_and_a_done_one_resets_the_count(tmp_path: Path) -> None:
    bench = Bench(tmp_path, trip_after=3)
    for name in ("a", "b", "c", "d", "e"):
        bench.add(name)
    for n, state in ((1, "failed"), (2, "done"), (3, "failed"), (4, "stuck")):
        bench.tick()
        bench.launcher.end(f"t-{n}-1", state, failed_node="checks", detail="red")
    bench.tick()
    assert bench.store.meta("tripped") == ""  # two in a row after the done one
    bench.launcher.end("t-5-1", "failed", failed_node="checks", detail="red")
    bench.add("f")
    bench.tick()
    assert "3 tickets in a row" in bench.store.meta("tripped")
    assert bench.tick() is True
    assert bench.state("t-6") == "-"  # nothing new is taken until a person resets it


def test_a_ticket_started_too_many_times_is_parked(tmp_path: Path) -> None:
    bench = Bench(tmp_path, max_launches=3)
    bench.add("alpha")
    for _ in range(20):
        bench.tick(after=10)
        if "t-1-1" in bench.launcher.live:
            bench.launcher.end("t-1-1", "waiting", wake_at=bench.now[0])
    assert bench.state() == "parked"
    assert len(bench.launcher.spawned) == 3
    assert "started 3 times" in bench.tracker.notes("t-1")[0]


def test_no_free_slot_waits_and_spends_no_launch(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    bench.launcher.end("t-1-1", "no_slot")
    bench.tick()
    work = bench.store.get("t-1")
    assert work is not None
    assert (work.state, work.wait, work.launches, work.crashes) == ("queued", "slot", 0, 0)


def test_a_done_ticket_that_is_opened_again_unchanged_is_not_run_again(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    bench.launcher.end("t-1-1", "done")
    bench.tick()
    bench.tracker.reopen("t-1")
    for _ in range(3):
        bench.tick()
    assert len(bench.launcher.spawned) == 1


def test_a_tracker_that_cannot_be_read_is_asked_less_and_less_and_the_runs_go_on(tmp_path: Path) -> None:
    bench = Bench(tmp_path, poll_s=10, max_parallel=2)
    bench.add("alpha")
    bench.tick()
    asked: list[float] = []
    real = bench.tracker.ready

    def down(label: str) -> list[object]:
        asked.append(bench.now[0])
        message = "down"
        raise TrackerError(message)

    bench.tracker.ready = down  # type: ignore[method-assign,assignment]
    for _ in range(200):
        bench.tick(after=5)
    gaps = [b - a for a, b in itertools.pairwise(asked)]
    assert gaps[:4] == [20.0, 40.0, 80.0, 160.0]
    assert max(gaps) <= 605
    assert bench.state() == "running"
    bench.tracker.ready = real  # type: ignore[method-assign]
    bench.launcher.end("t-1-1", "done")
    bench.tick(after=600)
    assert bench.state() == "done"


def test_a_close_the_tracker_could_not_take_is_tried_again_on_the_next_pass(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    bench.launcher.end("t-1-1", "done")
    real = bench.tracker.close_claimed

    def down(claim: Claim, reason: str) -> object:
        message = "down"
        raise TrackerError(message)

    bench.tracker.close_claimed = down  # type: ignore[method-assign,assignment]
    bench.tick()
    assert bench.state() == "running"
    bench.tracker.close_claimed = real  # type: ignore[method-assign]
    bench.tick()
    assert bench.state() == "done"
    assert len(bench.launcher.spawned) == 1


def test_a_run_found_alive_is_adopted_and_not_started_a_second_time(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    work = bench.store.get("t-1")
    assert work is not None
    bench.store.put(replace(work, state="queued"))  # as a stop leaves it, with the process still there
    bench.tick()
    assert bench.state() == "running"
    assert bench.launcher.spawned == [("t-1-1", 1)]
    bench.launcher.end("t-1-1", "done")
    bench.tick()
    assert bench.state() == "done"  # its result counts: the launch number did not move


def test_a_run_that_asked_the_owner_holds_no_place_and_wakes_on_the_answer(bench: Bench) -> None:
    bench.add("alpha")
    bench.add("beta")
    bench.tick()
    bench.launcher.end("t-1-1", "waiting", wake_at=bench.now[0] + 86400, waiting_on="owner")
    bench.tick()
    work = bench.store.get("t-1")
    assert work is not None
    assert (work.state, work.wait) == ("queued", "owner")
    assert bench.launcher.spawned[-1] == ("t-2-1", 1)  # the factory goes on with the next ticket while the owner is away
    bench.tick(after=3600)
    assert ("t-1-1", 2) not in bench.launcher.spawned
    bench.asked["t-1-1"] = [("answer", "i1")]
    bench.tick()
    assert ("t-1-1", 2) not in bench.launcher.spawned  # answered, but the one place is taken by beta
    bench.launcher.end("t-2-1", "done")
    bench.tick()
    bench.tick()
    assert bench.launcher.spawned[-1] == ("t-1-1", 2)


def test_a_run_the_owner_stopped_is_parked_without_counting_against_the_factory_and_a_retry_resumes_it(tmp_path: Path) -> None:
    bench = Bench(tmp_path, trip_after=1)
    bench.add("alpha")
    bench.tick()
    bench.launcher.end("t-1-1", "stopped")
    bench.tick()
    assert bench.state() == "parked"
    assert bench.store.meta("tripped") == ""
    for _ in range(3):
        bench.tick()
    assert len(bench.launcher.spawned) == 1
    bench.asked["t-1-1"] = [("retry", "i1")]
    bench.tick()
    assert bench.launcher.spawned[-1] == ("t-1-1", 1)  # the same run id: the run itself takes the retry from there
    assert bench.tracker.ready("factory") == []
    del bench.asked["t-1-1"]  # the run confirmed it
    bench.launcher.end("t-1-1", "done")
    bench.tick()
    assert bench.state() == "done"


def test_a_retry_the_run_never_confirms_is_acted_on_once_and_not_in_a_loop(tmp_path: Path) -> None:
    bench = Bench(tmp_path, max_crashes=1)
    bench.add("alpha")
    bench.tick()
    bench.launcher.end("t-1-1", "failed", failed_node="checks")
    bench.tick()
    bench.asked["t-1-1"] = [("retry", "i1")]  # and it stays pending: every launch dies before the run can confirm it
    for _ in range(50):
        bench.tick(after=bench.config.spawn_grace_s)
        bench.launcher.live.clear()
    assert len(bench.launcher.spawned) == 2
    assert bench.state() == "parked"
    bench.asked["t-1-1"].append(("retry", "i2"))  # asked again: once more
    for _ in range(50):
        bench.tick(after=bench.config.spawn_grace_s)
        bench.launcher.live.clear()
    assert len(bench.launcher.spawned) == 3


def test_a_stop_acts_on_a_result_that_is_already_there_and_asks_every_run_before_it_forces_any(tmp_path: Path) -> None:
    bench = Bench(tmp_path, max_parallel=3)
    for name in ("a", "b", "c"):
        bench.add(name)
    bench.tick()
    bench.launcher.end("t-1-1", "failed", failed_node="checks")  # ended after the last look, before the stop
    bench.loop.halt()
    assert bench.state("t-1") == "parked"  # not queued to run again
    assert bench.launcher.asked == ["t-2-1", "t-3-1"]
    assert bench.launcher.killed == ["t-2-1", "t-3-1"]
    for ticket in ("t-2", "t-3"):
        work = bench.store.get(ticket)
        assert work is not None
        assert (work.state, work.wait, work.launches, work.crashes) == ("queued", "stopped", 1, 0)


def test_a_tracker_that_fails_in_the_middle_of_a_claim_does_not_make_the_loop_take_more_than_its_share(bench: Bench) -> None:
    for name in ("a", "b", "c"):
        bench.add(name)
    real = bench.tracker.claim

    def lost_answer(task: object, holder: str) -> object:
        real(task, holder)  # type: ignore[arg-type]
        message = "timed out"
        raise TrackerError(message)

    bench.tracker.claim = lost_answer  # type: ignore[method-assign,assignment]
    bench.tick()
    assert [w.ticket for w in bench.store.active()] == ["t-1"]
    bench.tick()
    assert bench.state("t-1") == "running"  # the next pass found the claim was taken after all


def test_the_local_tracker_keeps_the_dispatch_contract(tmp_path: Path) -> None:
    now = [0.0]
    t = LocalTracker(tmp_path / "t.json", lease_s=10, clock=lambda: now[0])
    assert list(t.ready("factory")) == []
    t.add("Alpha", acceptance="a")
    t.add("Beta", acceptance="b")
    t.add("Other", acceptance="c", labels=("else",))
    a, b = t.ready("factory")
    mine = t.claim(a, "me")
    assert [h.id for h in t.ready("factory")] == [b.id]
    with pytest.raises(StaleError):
        t.claim(a, "them")
    t.renew(mine)
    now[0] = 11  # the lease lapsed
    theirs = t.claim(a, "them")
    for call in (lambda: t.renew(mine), lambda: t.close_claimed(mine, "old"), lambda: t.release(mine)):
        with pytest.raises(StaleError):
            call()
    assert t.close_claimed(theirs, "done").closed
    with pytest.raises(StaleError):
        t.close_claimed(theirs, "again")
    t.release(t.claim(b, "me"))
    assert [h.id for h in t.ready("factory")] == [b.id]
    held = t.claim(b, "me")
    now[0] = 100
    t.renew(held)  # lapsed, taken by nobody: still the holder's
    (tmp_path / "t.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(TrackerError) as failed:
        t.ready("factory")
    assert failed.value.kind == "failed"


def test_settings_come_from_the_local_file_and_the_command_line_wins(tmp_path: Path) -> None:
    (tmp_path / ".yose").mkdir()
    (tmp_path / ".yose" / "loop.toml").write_text('workflow = "w.yaml"\nmax_parallel = 3\n', encoding="utf-8")
    config = load(tmp_path, max_parallel=2, label=None)
    assert (config.workflow, config.max_parallel, config.label) == ("w.yaml", 2, "factory")
    assert config.named().holder.startswith("yose@")
    assert config.named("yose@before").holder == "yose@before"  # the name this repo's loop used before wins over the host's
    (tmp_path / ".yose" / "loop.toml").write_text("max_paralel = 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="max_paralel"):
        load(tmp_path)


def test_what_a_launch_printed_becomes_its_result(tmp_path: Path) -> None:
    done = _result(2, 0, '{"state": "failed", "failed_node": "checks", "outputs": {"checks": "red"}, "wake_at": null, "parked": "b"}', "")
    assert (done["launch"], done["state"], done["failed_node"]) == (2, "failed", "checks")
    assert done["detail"] == "red\nWhat it left uncommitted is on branch b."
    waiting = _result(1, 0, '{\n "state": "waiting",\n "wake_at": 12.5,\n "failed_node": "implement"\n}', "")
    assert (waiting["state"], waiting["wake_at"], waiting["waiting_on"]) == ("waiting", 12.5, "quota")
    events = tmp_path / "e.jsonl"
    events.write_text('{"type": "run", "state": "start"}\n{"type": "question", "id": "q1"}\nnot json\n', encoding="utf-8")
    assert _result(1, 0, '{"state": "waiting", "wake_at": 9}', "", events)["waiting_on"] == "owner"
    events.write_text('{"type": "question", "id": "q1"}\n{"type": "run", "state": "start"}\n', encoding="utf-8")
    assert _result(1, 0, '{"state": "waiting", "wake_at": 9}', "", events)["waiting_on"] == "quota"  # an older launch asked, not this one
    assert _result(1, 1, "", "Traceback ...\nyosefactory.slots.NoFreeSlotError: no free slot (1 blocked)\n")["state"] == "no_slot"
    assert _result(1, 1, "", "the log said: no free slot, NoFreeSlotError\nValueError: other")["state"] == "error"
    assert _result(1, 1, "", "Traceback ...")["state"] == "error"
    assert _result(1, 0, "not json", "")["state"] == "error"
