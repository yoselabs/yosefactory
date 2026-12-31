from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from typing import TYPE_CHECKING

from yosefactory import box, repo_box
from yosefactory.git_env import for_repo
from yosefactory.place import env_for

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from yosefactory.slots import Lease

_BOX_DENIED = 126

__all__ = ["BOOTSTRAP", "INPUTS", "BootstrapError", "fingerprint", "is_ready", "policy_ref", "prepare", "remote_branch", "wanted_slots"]

BOOTSTRAP = ("just", "bootstrap")
COUNT = ("just", "--evaluate", "yose_slots")
INPUTS = ("uv.lock", "justfile")

type Run = Callable[[tuple[str, ...], Path], tuple[int, str]]


class BootstrapError(Exception):
    def __init__(self, slot: str, output: str) -> None:
        super().__init__(f"bootstrap failed in {slot}")
        self.slot = slot
        self.output = output


def run_bootstrap(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
    if argv == COUNT and shutil.which(argv[0]) is None:
        if why := box.check():
            return 126, why
        return 127, "just is not on PATH"
    code, output = repo_box.run(argv, cwd, options=repo_box.LaunchOptions(env=env_for("tool", os.environ)))
    return (126 if code is None else code), output


def wanted_slots(repo: Path, *, run: Run = run_bootstrap) -> int:

    code, out = run(COUNT, repo)
    if code == _BOX_DENIED:
        raise BootstrapError(str(repo), out)
    text = out.strip()
    return int(text) if code == 0 and text.isdigit() and int(text) > 0 else 1


def is_ready(slot: Path, inputs: tuple[str, ...] = INPUTS) -> bool:
    marker = slot.parent / f"{slot.name}.ready"
    return marker.exists() and json.loads(marker.read_text(encoding="utf-8")).get("inputs") == _digest(slot, inputs)


def prepare(lease: Lease, *, run: Run = run_bootstrap, inputs: tuple[str, ...] = INPUTS) -> bool:

    if is_ready(lease.path, inputs):
        return False
    marker = lease.path.parent / f"{lease.name}.ready"
    fingerprint = _digest(lease.path, inputs)
    code, output = run(BOOTSTRAP, lease.path)
    if code != 0:
        raise BootstrapError(lease.name, output)
    marker.write_text(json.dumps({"inputs": fingerprint}), encoding="utf-8")
    return True


def fingerprint(files: Mapping[str, bytes]) -> str:

    h = hashlib.sha256()
    for name, data in files.items():
        h.update(name.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def _digest(root: Path, inputs: tuple[str, ...]) -> str:
    return fingerprint({name: (root / name).read_bytes() if (root / name).is_file() else b"" for name in inputs})


def remote_branch(base: str) -> str:
    return base.removeprefix("origin/") if base.startswith("origin/") else "main"


def policy_ref(root: Path, base: str, default: str) -> str:
    if base.startswith("origin/"):
        return base
    known = subprocess.run(("git", "rev-parse", "--verify", "-q", default), cwd=root, env=for_repo(), capture_output=True, check=False)
    return default if known.returncode == 0 else base
