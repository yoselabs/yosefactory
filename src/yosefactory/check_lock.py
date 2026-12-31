from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["one_check_at_a_time"]


def _path() -> Path:
    return Path(os.environ.get("YOSE_CHECK_LOCK") or Path.home() / ".yose" / "check.lock")


@contextmanager
def one_check_at_a_time() -> Generator[None]:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
