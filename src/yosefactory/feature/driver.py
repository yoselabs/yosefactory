from __future__ import annotations

import faulthandler
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from any_slot import SlotError

from yosefactory.feature.cap import CapReachedError
from yosefactory.feature.controller import BusyError, settle
from yosefactory.feature.real import build_world
from yosefactory.feature.record import Question, Record, put_question, records_dir

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from yosefactory.feature.controller import World

__all__ = ["Driver", "driver_for", "ids_with_a_go"]

_SEEN = 40
_FIRST_DELAY_S = 30.0
_LONGEST_DELAY_S = 3600.0
_QUESTION = "driver-failed"
_SLOW_PASS_S = 30.0
_STALL_DUMP_S = 120.0
_STDERR_FD = 2


def ids_with_a_go(root: Path, repo: Path) -> list[str]:
    folder = root / "features" / repo.name
    if not folder.is_dir():
        return []
    found: list[str] = []
    for path in sorted(folder.iterdir()):
        if not path.is_dir():
            continue
        feature = Record(root, repo.name, path.name).feature_json()
        if feature.spec_revision > 0 and not feature.abandoned and not feature.merged:
            found.append(path.name)
    return found


class Driver:
    def __init__(self, root: Path, repo: Path, world_for: Callable[[Record], World], clock: Callable[[], float] = time.monotonic) -> None:
        self.root = root
        self.repo = repo
        self.world_for = world_for
        self.clock = clock
        self._thread: threading.Thread | None = None
        self._failures: dict[str, int] = {}
        self._retry_at: dict[str, float] = {}
        self.said: list[str] = []
        self._took = ""

    def pass_once(self) -> list[str]:
        out: list[str] = []
        for feature in ids_with_a_go(self.root, self.repo):
            if self.clock() < self._retry_at.get(feature, 0.0):
                continue
            out += self._work(feature)
        return out

    def _work(self, feature: str) -> list[str]:
        started = self.clock()
        faulthandler.dump_traceback_later(_STALL_DUMP_S, file=_STDERR_FD)
        try:
            with ThreadPoolExecutor(max_workers=1) as one:
                attempt = one.submit(self._settle, feature)
        finally:
            faulthandler.cancel_dump_traceback_later()
        self._slow(feature, self.clock() - started)
        failure = attempt.exception()
        self._after(feature, failure)
        return [] if failure is not None else attempt.result()

    def _slow(self, feature: str, seconds: float) -> None:
        if seconds >= _SLOW_PASS_S:
            sys.stderr.write(f"feature driver: {feature}: a pass took {seconds:.0f}s; its last round: {self._took or 'no stages'}\n")

    def _settle(self, feature: str) -> list[str]:
        record = Record(self.root, self.repo.name, feature)
        try:
            report = settle(self.world_for(record))
            self._took = report.took
        except BusyError:
            return []
        except (CapReachedError, SlotError) as exc:
            return [f"{feature}: stopped, {exc}"]
        return [f"{feature}: {line}" for line in report.did]

    def _after(self, feature: str, failure: BaseException | None) -> None:
        if failure is None:
            self._failures.pop(feature, None)
            self._retry_at.pop(feature, None)
            record = Record(self.root, self.repo.name, feature)
            for q in record.questions():
                if q.id == _QUESTION and not q.answer:
                    put_question(record, Question(q.id, q.text, q.options, q.cost, "the driver works again"))
            return
        count = self._failures.get(feature, 0) + 1
        self._failures[feature] = count
        self._retry_at[feature] = self.clock() + min(_FIRST_DELAY_S * 2 ** (count - 1), _LONGEST_DELAY_S)
        what = f"{type(failure).__name__}: {str(failure)[:300]}"
        put_question(
            Record(self.root, self.repo.name, feature),
            Question(_QUESTION, f"failed {count} time(s); retrying with a growing delay: {what}", (), "cheap"),
        )
        self.said = [*self.said, f"{feature}: failed: {what}"][-_SEEN:]
        sys.stderr.write(f"feature driver: {feature}: failed: {what}\n")

    def tick(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="feature-driver", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        self.said = [*self.said, *self.pass_once()][-_SEEN:]

    def join(self) -> None:
        if self._thread is not None:
            self._thread.join()


def driver_for(repo: Path, environ: Mapping[str, str]) -> Driver:
    return Driver(records_dir(environ), repo, lambda record: build_world(repo, record, environ))
