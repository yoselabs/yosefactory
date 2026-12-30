"""An ordinary checkout's writable admin view must not make its whole common directory writable."""

from __future__ import annotations

import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from any_sandbox import UnenforceableError

if TYPE_CHECKING:
    from collections.abc import Generator

_MUTABLE = ("HEAD", "index", "logs/HEAD")
_TRANSIENT = ("COMMIT_EDITMSG", "ORIG_HEAD", "FETCH_HEAD")
_SHARED = ("objects", "yose", "gate-logs")
_LIMIT = 128 * 1024 * 1024


def _regular(path: Path) -> bytes | None:
    if not path.exists() and not path.is_symlink():
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            message = "git admin state is not a regular file"
            raise UnenforceableError(message)
        data = stream.read(_LIMIT + 1)
        if len(data) > _LIMIT:
            message = "git admin state exceeds the safe copy limit"
            raise UnenforceableError(message)
        return data


def _save(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".yose-admin-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        Path(name).replace(path)
    finally:
        Path(name).unlink(missing_ok=True)


def _mounts(common: Path, view: Path) -> list[str]:
    binds = ["--bind", str(view), str(common)]
    for entry in common.iterdir():
        if entry.name in (*_MUTABLE, *_TRANSIENT, "logs"):
            continue
        if entry.is_symlink():
            (view / entry.name).symlink_to(entry.readlink())
            continue
        kind = "--bind" if entry.name in _SHARED else "--ro-bind"
        binds.extend((kind, str(entry), str(entry)))
    if (common / "logs").is_dir():
        for entry in (common / "logs").iterdir():
            if entry.is_symlink():
                (view / "logs" / entry.name).symlink_to(entry.readlink())
            elif entry.name != "HEAD":
                binds.extend(("--ro-bind", str(entry), str(entry)))
    return binds


def _populate(view: Path, common: Path, before: dict[str, bytes | None]) -> None:
    (view / "logs").mkdir()
    for name, data in before.items():
        if data is not None:
            (view / name).write_bytes(data)
    for name in _TRANSIENT:
        if (data := _regular(common / name)) is not None:
            (view / name).write_bytes(data)


@contextmanager
def normal_git(cwd: Path, common: Path | None) -> Generator[list[str]]:
    """Only index, HEAD, HEAD's reflog and explicit shared grants reach the host; other admin writes are disposable."""
    if common is None or common != cwd / ".git":
        yield []
        return
    for name in _SHARED:
        if (common / name).is_symlink():
            message = "shared git output directory is a symlink"
            raise UnenforceableError(message)
        (common / name).mkdir(exist_ok=True)
    before = {name: _regular(common / name) for name in _MUTABLE}
    with tempfile.TemporaryDirectory(prefix="yose-git-view-") as temporary:
        view = Path(temporary)
        _populate(view, common, before)
        try:
            yield _mounts(common, view)
        finally:
            after = {name: _regular(view / name) for name in _MUTABLE}
            if any(_regular(common / name) != original for name, original in before.items()):
                message = "git admin state changed concurrently; refusing to overwrite it"
                raise UnenforceableError(message)
            for name, data in after.items():
                if data != before[name]:
                    _save(common / name, data)
