from __future__ import annotations

import sys
import threading
from typing import TYPE_CHECKING

from any_slot import SlotError

from yosefactory.feature.cap import CapReachedError
from yosefactory.feature.controller import BusyError, settle
from yosefactory.feature.real import build_world
from yosefactory.feature.record import Record, records_dir

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from yosefactory.feature.controller import World

__all__ = ["Driver", "driver_for", "ids_with_a_go"]

_SEEN = 40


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
    def __init__(self, root: Path, repo: Path, world_for: Callable[[Record], World]) -> None:
        self.root = root
        self.repo = repo
        self.world_for = world_for
        self._thread: threading.Thread | None = None
        self.said: list[str] = []

    def pass_once(self) -> list[str]:
        out: list[str] = []
        for feature in ids_with_a_go(self.root, self.repo):
            record = Record(self.root, self.repo.name, feature)
            try:
                report = settle(self.world_for(record))
            except BusyError:
                continue
            except (CapReachedError, SlotError) as exc:
                out.append(f"{feature}: stopped, {exc}")
                continue
            out += [f"{feature}: {line}" for line in report.did]
        return out

    def tick(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="feature-driver", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        self.said = [*self.said, *self.pass_once()][-_SEEN:]
        for line in self.said[-1:]:
            sys.stderr.write(f"feature driver: {line}\n")

    def join(self) -> None:
        if self._thread is not None:
            self._thread.join()


def driver_for(repo: Path, environ: Mapping[str, str]) -> Driver:
    return Driver(records_dir(environ), repo, lambda record: build_world(repo, record, environ))
