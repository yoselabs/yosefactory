"""The loop: take the next ready ticket, start its run, watch it, act on how it ended; again, until told to stop.

Each pass (:meth:`Loop.tick`) reads the rows (:mod:`yosefactory.loop.state`) and moves each one step. Nothing is kept in memory
between passes, so there is no recovery path: a loop started after a kill, a crash or a reboot does the same pass over the same
rows. Every step is written so that doing it twice is harmless (an intent row before a tracker call, a result file that stays
until it is acted on), and a run is started only when its kernel lock says it is not alive.

Against runaway work: a ticket that fails is parked and never started again until its text changes or a person asks; a ticket
whose launches keep dying is parked after ``max_crashes``; and after ``trip_after`` tickets parked in a row the loop takes no new
ticket until a person resets it.
"""

from __future__ import annotations

import contextlib
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, replace
from typing import TYPE_CHECKING

from any_lease import Leases

from yosefactory.loop.faults import point
from yosefactory.loop.files import write_json
from yosefactory.loop.state import ACTIVE, Store, Work
from yosefactory.loop.tracker import Claim, Held, StaleError, Tickets, TrackerError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from yosefactory.loop.config import Config
    from yosefactory.loop.procs import Launcher, Result

__all__ = ["AlreadyRunningError", "Loop", "request_stop"]

_NOTE = 1500
_QUOTA_FLOOR_S = 5.0
_NO_TIME_WAIT_S = 300.0  # a wait that named no time
_SLOT_WAIT_S = 60.0
_BACKOFF_CAP_S = 900.0
_POLL_CAP_S = 600.0


class AlreadyRunningError(Exception):
    """Another loop holds this repo; two loops would start the same ticket twice."""


def request_stop(repo: Path, mode: str = "now") -> None:
    """Ask the repo's loop to stop: ``now`` stops its runs (they resume at the next start), ``drain`` lets them finish first.

    An empty ``mode`` takes the request back, which lets a paused service loop go on.
    """
    path = repo / ".yose" / "loop" / "stop"
    if not mode:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(mode, encoding="utf-8")


class Loop:
    def __init__(
        self,
        repo: Path,
        config: Config,
        tickets: Tickets,
        store: Store,
        launcher: Launcher,
        *,
        clock: Callable[[], float] = time.time,
        command: Callable[[Work, str], Sequence[str]] | None = None,
        intents: Callable[[str], Sequence[tuple[str, str]]] | None = None,
    ) -> None:
        self._repo, self._config, self._tickets, self._store, self._launcher = repo, config, tickets, store, launcher
        self._clock = clock
        self._command = command or self._yose_run
        self._intents = intents  # run id -> (kind, id) of what the owner asked and the run has not confirmed: answer | approve | retry
        self._next_intents = float("-inf")
        self._stop_file = repo / ".yose" / "loop" / "stop"
        self._signal = ""
        self._renewed = float("-inf")
        self._next_poll = float("-inf")
        self._poll_fails = 0
        self._poll_s = config.poll_s
        self._nothing_ready = False
        self._published: list[object] | None = None

    # --- the loop ---

    def run(self, *, once: bool = False, service: bool = False, sleep: Callable[[float], None] = time.sleep) -> str:
        """Tick until stopped. ``once`` also ends it when nothing is held and nothing is ready. Returns stopped | drained | idle.

        ``service`` is for a loop that launchd keeps alive: a stop request pauses it instead of ending it (launchd would start an
        ended one again at once), and it goes on when the request is taken back. A signal ends it either way.
        """
        held = Leases(self._repo / ".yose" / "leases").try_claim("loop", label=self._config.holder)
        if held is None:
            raise AlreadyRunningError(str(self._repo))
        with held:
            if not service:
                self._stop_file.unlink(missing_ok=True)  # a stop asked of an earlier loop is not for this one
            if once:
                self._poll_s = min(self._poll_s, self._config.tick_s)
            main = threading.current_thread() is threading.main_thread()
            old = {s: signal.signal(s, self._on_signal) for s in (signal.SIGTERM, signal.SIGINT)} if main else {}
            try:
                while True:
                    mode = self.mode()
                    if mode == "now":
                        self.halt()
                        if self._signal or not service:
                            return "stopped"
                    else:
                        idle = self.tick(drain=mode == "drain")
                        if mode == "drain" and not service and not any(w.state == "running" for w in self._store.active()):
                            return "drained"
                        if once and idle:
                            return "idle"
                    self._publish()
                    sleep(self._config.tick_s)
            finally:
                for signum, handler in old.items():
                    signal.signal(signum, handler)

    def _publish(self) -> None:
        """The rows as a file (``.yose/loop/status.json``), rewritten when they change, for readers that only read files."""
        rows: list[object] = [{**asdict(w), "run_id": w.run_id} for w in self._store.all()]
        if rows != self._published:
            self._published = rows
            write_json(self._stop_file.with_name("status.json"), {"tripped": self._store.meta("tripped"), "tickets": rows})

    def _on_signal(self, _signum: int, _frame: object) -> None:
        self._signal = "now"

    def mode(self) -> str:
        if self._signal:
            return self._signal
        try:
            return self._stop_file.read_text(encoding="utf-8").strip() or "now"
        except OSError:
            return ""

    def halt(self) -> None:
        """Stop every run. The row is set back to queued first, so a kill here leaves nothing that reads as a crash."""
        now = self._clock()
        stopping: list[Work] = []
        for work in self._store.active():
            if work.state != "running":
                continue
            seen = self._launcher.seen(work.run_id, work.launches)
            if seen.result is not None:  # it ended just now: act on that, or the next start would run a finished ticket again
                self._finish(work, seen.result, now)
                continue
            # The launch number stays: if this loop dies before the run does, the next one adopts it and must know its result.
            self._requeue(work, now, wait="stopped", note="stopped with the loop; resumes at the next start")
            self._launcher.ask(work.run_id)  # everyone is asked first, so their grace periods run side by side
            stopping.append(work)
        for work in stopping:
            self._launcher.kill(work.run_id, self._config.kill_grace_s)

    def tick(self, *, drain: bool = False) -> bool:
        """One pass over every held ticket, then new ones. True when nothing is held and the last look found nothing to take."""
        now = self._clock()
        for work in self._store.active():
            if work.state == "running":
                self._watch(work, now)
            elif work.state == "claiming":
                self._settle(work, now)
        self._renew(now)  # after the results: a ticket this loop closed or released just before it died is not a lost claim
        if drain:
            return False
        self._owner(now)
        self._take(now)
        running = sum(w.state == "running" for w in self._store.active())
        for work in self._store.active():
            if work.state == "queued" and (work.wake_at is None or work.wake_at <= now) and running < self._config.max_parallel:
                self._launch(work, now)
                running += 1
        return self._nothing_ready and not self._store.active()

    # --- tickets in ---

    def _take(self, now: float) -> None:
        if self._store.meta("tripped"):
            self._nothing_ready = True
            return
        active = [w for w in self._store.active() if w.wait != "owner"]  # a question to the owner may take a day: it holds no place
        free = self._config.max_parallel - len(active)
        waiting_for_quota = any(w.wait == "quota" and w.wake_at is not None and w.wake_at > now for w in active)
        if now < self._next_poll or free <= 0 or waiting_for_quota:  # a new ticket would only join the wait and hold a slot
            return
        try:
            ready = self._tickets.ready(self._config.label)
        except TrackerError:
            self._poll_fails += 1
            self._next_poll = now + min(max(self._poll_s, 1.0) * 2**self._poll_fails, _POLL_CAP_S)
            return
        self._poll_fails, self._next_poll = 0, now + self._poll_s
        taken = 0
        for held in ready:
            if taken >= free:
                break
            row = self._eligible(held)
            if row is not None:
                taken += self._claim(row, held, now)
        self._nothing_ready = taken == 0

    def _owner(self, now: float) -> None:
        """What the owner asked through the UI: an answer wakes the run that waits for it, a retry starts a parked run again."""
        if self._intents is None or now < self._next_intents:
            return
        self._next_intents = now + self._poll_s
        for work in self._store.all():
            if work.state == "queued" and work.wait == "owner" and work.wake_at is not None and work.wake_at > now:
                if any(kind in ("answer", "approve") for kind, _ in self._intents(work.run_id)):
                    self._store.put(replace(work, wake_at=None))
            elif work.state == "parked":
                self._retry(work, now)

    def _retry(self, work: Work, now: float) -> None:
        """Start a parked run again for a retry the owner asked for, once per request: a run that dies before it confirms the
        request leaves it pending, and acting on it again and again would be a loop of launches."""
        if self._intents is None:
            return
        asked = [intent for kind, intent in self._intents(work.run_id) if kind == "retry"]
        acted = self._store.meta(f"retried/{work.run_id}")
        if not asked or asked[-1] == acted:
            return
        self._store.set_meta(f"retried/{work.run_id}", asked[-1])
        again = replace(work, state="claiming", launches=0, crashes=0, wake_at=None, wait="", note="")
        self._claim(again, Held(work.ticket, "", work.fingerprint), now)  # the same run id: the run itself takes the retry

    def _eligible(self, held: Held) -> Work | None:
        """The row a ready ticket would start with, or None when it must not be started (held already, or ended and unchanged)."""
        old = self._store.get(held.id)
        if old is None:
            return Work(held.id, held.fingerprint, "claiming")
        if old.state in ACTIVE:
            return None
        if old.fingerprint == held.fingerprint:
            # lost and free again: go on with the same run. done or parked with the same text: never again on its own.
            return replace(old, state="claiming", wake_at=None, wait="", note="") if old.state == "lost" else None
        return Work(held.id, held.fingerprint, "claiming", attempt=old.attempt + 1)  # new text: a new run

    def _claim(self, row: Work, held: Held, now: float) -> int:
        previous = self._store.get(held.id)
        self._store.put(replace(row, since=now))
        point("claim.before")
        try:
            self._tickets.claim(held, self._config.holder)
        except StaleError:
            if previous is None:
                self._store.delete(held.id)
            else:
                self._store.put(previous)
            return 0
        except TrackerError:
            return 1  # taken or not is unknown: the row stays claiming, counts as taken, and the next pass asks
        point("claim.after")
        self._store.put(replace(row, state="queued", since=now))
        return 1

    def _settle(self, work: Work, now: float) -> None:
        """A row left at claiming: a renew tells whether the claim was taken."""
        try:
            self._tickets.renew(Claim(work.ticket, self._config.holder))
        except StaleError:
            self._store.put(replace(work, state="lost", since=now, note="the claim was not taken"))  # keeps the attempt number
        except TrackerError:
            return
        else:
            self._store.put(replace(work, state="queued", since=now))

    def _renew(self, now: float) -> None:
        if now - self._renewed < self._config.renew_s:
            return
        self._renewed = now
        for work in self._store.active():
            if work.state == "claiming":
                continue
            try:
                self._tickets.renew(Claim(work.ticket, self._config.holder))
            except StaleError:
                if work.state == "running":
                    self._launcher.kill(work.run_id, self._config.kill_grace_s)
                self._store.put(replace(work, state="lost", since=now, note="the tracker gave the ticket to someone else, or closed it"))
            except TrackerError:
                continue  # the tracker is down; the work goes on

    # --- runs ---

    def _yose_run(self, work: Work, text: str) -> Sequence[str]:
        c = self._config
        argv = [sys.executable, "-m", "yosefactory", "run", "--workflow", c.workflow, "--repo", str(self._repo), "--task", text]
        argv += ["--run-id", work.run_id, "--base", c.base]
        return argv if c.budget_usd is None else [*argv, "--budget-usd", str(c.budget_usd)]

    def _launch(self, work: Work, now: float) -> None:
        if self._launcher.alive(work.run_id):  # a run an earlier loop left alive: adopt it, never start a second
            self._store.put(replace(work, state="running", since=now, wake_at=None, wait=""))
            return
        if work.launches >= self._config.max_launches:
            self._park(work, f"started {work.launches} times without finishing", now)
            return
        if self._landed(work):  # the owner merged it by hand in between: a relaunch would spend again on landed work
            self._park(work, f"already landed on {self._config.base}", now, counts=False)
            return
        try:
            text = self._tickets.text(work.ticket)
        except TrackerError:
            return
        launch = work.launches + 1
        self._launcher.prepare(work.run_id, launch, self._command(work, text))
        point("launch.before-row")
        self._store.put(replace(work, state="running", launches=launch, since=now, wake_at=None, wait=""))
        point("launch.before-spawn")
        self._launcher.spawn(work.run_id)
        point("launch.after-spawn")

    def _landed(self, work: Work) -> bool:
        """True when the run's branch ``yose/<run id>`` has work and the base holds it already: merged with a merge commit, or
        squashed or rebased to one commit with the same change. Any doubt (no branch, no work, git fails) is False."""

        def git(*args: str) -> str | None:
            done = subprocess.run(["git", "-C", str(self._repo), *args], capture_output=True, text=True, check=False)
            return done.stdout.strip() if done.returncode == 0 else None

        base = self._config.base
        tip = git("rev-parse", "--verify", "-q", f"yose/{work.run_id}^{{commit}}")
        tip = tip or git("rev-parse", "--verify", "-q", f"origin/yose/{work.run_id}^{{commit}}")
        fork = git("merge-base", base, tip) if tip else None
        if not tip or not fork:
            return False
        if fork == tip:  # an ancestor of the base: landed by a merge commit, unless it sits on the base's own line (no work yet)
            return tip not in (git("rev-list", "--first-parent", base) or tip).split()
        if git("rev-parse", f"{tip}^{{tree}}") == git("rev-parse", f"{fork}^{{tree}}"):
            return False
        ident = ("-c", "user.name=yose", "-c", "user.email=yose@localhost")
        squashed = git(*ident, "commit-tree", f"{tip}^{{tree}}", "-p", fork, "-m", "squash")  # the branch as one commit
        return bool(squashed) and (git("cherry", base, squashed) or "").startswith("-")

    def _watch(self, work: Work, now: float) -> None:
        c = self._config
        seen = self._launcher.seen(work.run_id, work.launches)
        if seen.result is not None:
            self._finish(work, seen.result, now)
        elif seen.busy:  # the launch found the run alive already: step back and adopt it on the next pass
            self._requeue(work, now, wait="", note="", unspent=True)
        elif seen.alive:
            why = ""
            if now - work.since > c.max_run_s:
                why = f"ran longer than {c.max_run_s:.0f}s"
            elif seen.progress_at is not None and now - max(seen.progress_at, work.since) > c.stall_s:
                quiet = f"quiet: recorded nothing for {c.stall_s:.0f}s; alive, not stopped"  # silence alone never kills a live run
                if work.note != quiet:
                    self._store.put(replace(work, note=quiet))
            if why:
                self._launcher.kill(work.run_id, c.kill_grace_s)
                self._crashed(work, why, now)
        elif now - work.since >= c.spawn_grace_s:
            self._crashed(work, "the run's process died without a result", now)

    def _finish(self, work: Work, result: Result, now: float) -> None:
        point("finish.before")
        if result.state == "done":
            note = ""
            try:
                self._tickets.close_claimed(Claim(work.ticket, self._config.holder), f"done by yose run {work.run_id}")
            except StaleError:
                note = "the tracker refused the close: it was closed already, or the claim was lost"
            except TrackerError:
                return  # the result stays on disk; the next pass closes
            point("finish.closed")
            self._store.put(replace(work, state="done", since=now, wake_at=None, wait="", note=note))
            self._store.set_meta("streak", "0")
        elif result.state == "waiting":
            point("wait.before")
            wake = max(result.wake_at or now + _NO_TIME_WAIT_S, now + _QUOTA_FLOOR_S)
            owner = result.waiting_on == "owner"
            self._requeue(
                work, now, wait="owner" if owner else "quota", note="asked the owner" if owner else "no license has quota", wake_at=wake
            )
        elif result.state == "no_slot":
            self._requeue(work, now, wait="slot", note="every slot is leased or blocked", wake_at=now + _SLOT_WAIT_S, unspent=True)
        elif result.state == "stopped":
            self._park(work, "stopped by the owner", now, counts=False)
        elif result.state in ("failed", "stuck"):
            self._park(work, f"{result.state} at {result.failed_node or '?'}: {result.detail}", now)
        else:
            self._crashed(work, f"{result.state}: {result.detail}", now)

    def _requeue(self, work: Work, now: float, *, wait: str, note: str, wake_at: float | None = None, unspent: bool = False) -> None:
        """Back to queued. ``unspent`` gives the launch back: it did no work of the run's own."""
        launches = max(work.launches - 1, 0) if unspent else work.launches
        self._store.put(replace(work, state="queued", launches=launches, since=now, wake_at=wake_at, wait=wait, note=note[:_NOTE]))

    def _crashed(self, work: Work, why: str, now: float) -> None:
        crashes = work.crashes + 1
        if crashes >= self._config.max_crashes:
            self._park(replace(work, crashes=crashes), f"{why} ({crashes} launches died)", now)
            return
        wake = now + min(self._config.backoff_s * 2 ** (crashes - 1), _BACKOFF_CAP_S)
        self._requeue(replace(work, crashes=crashes), now, wait="backoff", note=why, wake_at=wake)

    def _park(self, work: Work, why: str, now: float, *, counts: bool = True) -> None:
        """Give the ticket back with the reason on it and never start it again as it is. Safe to do twice."""
        text = f"yose stopped working on this (run {work.run_id}): {why[:_NOTE]}\n"
        text += "It starts again when the ticket text changes or it is retried."
        self._launcher.kill(work.run_id, self._config.kill_grace_s)  # a ticket is never given back with its run alive
        try:
            self._tickets.release(Claim(work.ticket, self._config.holder))
        except StaleError:
            pass
        except TrackerError:
            return  # the row stays as it is; the next pass parks
        with contextlib.suppress(TrackerError):  # the reason is in the row either way
            self._tickets.note(work.ticket, text)
        point("park.released")
        self._store.put(replace(work, state="parked", since=now, wake_at=None, wait="", note=why[:_NOTE]))
        if not counts:  # the owner's own stop says nothing about the factory's health
            return
        streak = int(self._store.meta("streak", "0")) + 1
        self._store.set_meta("streak", str(streak))
        if streak >= self._config.trip_after:
            self._store.set_meta("tripped", f"{streak} tickets in a row were parked; the last: {work.ticket}")
