"""Prepare a slot with the repo's own command: the repo knows how it is set up and how many slots it wants."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from typing import TYPE_CHECKING

from yosefactory import box, repo_box
from yosefactory.place import env_for

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from yosefactory.slots import Lease

__all__ = ["BOOTSTRAP", "INPUTS", "BootstrapError", "fingerprint", "prepare", "wanted_slots"]

BOOTSTRAP = ("just", "bootstrap")
COUNT = ("just", "--evaluate", "yose_slots")
INPUTS = ("uv.lock", "justfile")

type Run = Callable[[tuple[str, ...], Path], tuple[int, str]]


class BootstrapError(Exception):
    """The repo's bootstrap command failed in a slot; ``output`` is what it printed."""

    def __init__(self, slot: str, output: str) -> None:
        super().__init__(f"bootstrap failed in {slot}")
        self.slot = slot
        self.output = output


def _run(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
    if argv == COUNT and shutil.which(argv[0]) is None:
        if why := box.check():
            return 126, why
        return 127, "just is not on PATH"
    code, output = repo_box.run(argv, cwd, env=env_for("tool", os.environ))
    return (126 if code is None else code), output


def wanted_slots(repo: Path, *, run: Run = _run) -> int:
    """How many slots the repo wants: its justfile variable ``yose_slots``, else one."""
    code, out = run(COUNT, repo)
    if code == 126:
        raise BootstrapError(str(repo), out)
    text = out.strip()
    return int(text) if code == 0 and text.isdigit() and int(text) > 0 else 1


def prepare(lease: Lease, *, run: Run = _run, inputs: tuple[str, ...] = INPUTS) -> bool:
    """Run the repo's ``just bootstrap`` in the leased slot unless it already ran for the same inputs; True when it ran.

    The slot is ready for as long as the digest of ``inputs`` (files in the slot, by default the lock file and the justfile)
    is the one recorded when bootstrap last succeeded; a change of either runs it again. A failure records nothing.
    """
    marker = lease.path.parent / f"{lease.name}.ready"
    fingerprint = _digest(lease.path, inputs)
    if marker.exists() and json.loads(marker.read_text(encoding="utf-8")).get("inputs") == fingerprint:
        return False
    code, output = run(BOOTSTRAP, lease.path)
    if code != 0:
        raise BootstrapError(lease.name, output)
    marker.write_text(json.dumps({"inputs": fingerprint}), encoding="utf-8")
    return True


def fingerprint(files: Mapping[str, bytes]) -> str:
    """The digest of named input files (a missing one is empty bytes); the same value a ready marker records."""
    h = hashlib.sha256()
    for name, data in files.items():
        h.update(name.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def _digest(root: Path, inputs: tuple[str, ...]) -> str:
    return fingerprint({name: (root / name).read_bytes() if (root / name).is_file() else b"" for name in inputs})
