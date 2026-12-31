from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory.slots import Lease

if TYPE_CHECKING:
    from yosefactory.runner import Slots

__all__ = ["FOLDER", "GivenSlot", "lookup", "record"]

FOLDER = Path(".yose") / "given"


class _NotHeld:
    def release(self) -> None:
        return None


class GivenSlot:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.name = path.name
        self.calls: list[tuple[str, str]] = []

    def _lease(self, call: str, label: str) -> Lease:
        self.calls.append((call, label))
        return Lease(self.name, self.path, _NotHeld())

    def held(self, name: str) -> bool:
        self.calls.append(("held", name))
        return False

    def acquire(self, base: str, *, label: str) -> Lease:
        return self._lease(f"acquire {base}", label)

    def reacquire(self, name: str, *, label: str) -> Lease:
        return self._lease(f"reacquire {name}", label)

    def park(self, lease: Lease, label: str, why: str, /) -> str:
        self.calls.append((f"park {why}", label))
        return lease.name

    def shelve(self, lease: Lease, label: str, /) -> str:
        self.calls.append(("shelve", label))
        return lease.name

    def resume(self, name: str, base: str, /, *, label: str) -> Lease:
        return self._lease(f"resume {name} {base}", label)

    def settled(self, label: str) -> None:
        self.calls.append(("settled", label))


def record(repo: Path, run_id: str, slot: Path) -> None:
    folder = repo / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / run_id).write_text(str(slot), encoding="utf-8")


def lookup(repo: Path, run_id: str) -> Slots | None:
    marker = repo / FOLDER / run_id
    if not marker.is_file():
        return None
    return GivenSlot(Path(marker.read_text(encoding="utf-8").strip()))
