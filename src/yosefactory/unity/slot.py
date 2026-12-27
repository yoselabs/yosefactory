"""A slot's Unity Library: what state it is in, how it is seeded and warmed, and why a half-finished import is never trusted.

State is derived from disk every time. Two small files in the state folder (``<project>/Logs/yose`` by default, which
Unity's ignore rules cover and a Library copy does not carry) say what the factory knows: ``open.json`` is written before
every Editor launch and removed only when that launch ended by itself with an outcome that can be trusted, so finding it
means the last import may have been cut short; ``ready.json`` records the inputs the Library was last warmed for.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory.unity.editor import ERROR, FAIL, PASS, Outcome, Project, UnityError

if TYPE_CHECKING:
    from collections.abc import Callable

    from yosefactory.unity.editor import Editor

__all__ = ["INPUTS", "LOCK", "STATES", "Prepared", "fingerprint", "guarded", "prepare", "running", "seed", "state", "state_dir"]

INPUTS = ("ProjectSettings/ProjectVersion.txt", "Packages/manifest.json", "Packages/packages-lock.json")
LOCK = Path("Temp") / "UnityLockfile"
STATES = ("cold", "busy", "suspect", "stale", "ready")
OPEN, READY = "open.json", "ready.json"
# After these the Editor ended by itself and what it wrote can be believed; anything else leaves the slot suspect.
_SETTLED = {(PASS, ""), (FAIL, "compile"), (FAIL, "tests"), (ERROR, "licence"), (ERROR, "locked"), (ERROR, "no-tests")}
_GIVE_UP = 2

type Ps = Callable[[], str]


@dataclass(frozen=True, slots=True)
class Prepared:
    """What ``prepare`` found and did: the state before, whether it seeded or set a Library aside, and the warm run if one ran."""

    before: str
    seeded: bool
    set_aside: str
    outcome: Outcome | None

    @property
    def ready(self) -> bool:
        return self.outcome.ok if self.outcome is not None else self.before == "ready"


def state_dir(project: Project) -> Path:
    return project.root / "Logs" / "yose"


def _ps() -> str:
    return subprocess.run(("ps", "-axo", "pid=,command="), check=False, capture_output=True, text=True).stdout


def running(project: Project, *, ps: Ps = _ps) -> int | None:
    """The pid of an Editor that has ``project`` open, by its command line; None when there is none."""
    at = re.compile(re.escape(str(project.root)) + r"/?(\s|$)")
    for line in ps().splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdigit() and re.search(r"(?i)-projectpath\s", command) and at.search(command):
            return int(pid)
    return None


def fingerprint(project: Project, target: str) -> str:
    """A digest of what forces a new warm: the Editor version, the packages and the build target."""
    digest = hashlib.sha256(f"{project.version}\0{target}\0".encode())
    for name in INPUTS:
        path = project.root / name
        digest.update(name.encode() + b"\0" + (path.read_bytes() if path.is_file() else b"\0absent"))
    return digest.hexdigest()


def state(project: Project, where: Path, target: str, *, ps: Ps = _ps) -> str:
    """One of ``STATES``: busy (an Editor has it open), cold (no Library), suspect (a launch did not end by itself), stale, ready."""
    if running(project, ps=ps) is not None:
        return "busy"
    if not (project.root / "Library").is_dir():
        return "cold"
    if (where / OPEN).exists() or (project.root / LOCK).exists():
        return "suspect"
    return "ready" if _read(where / READY).get("inputs") == fingerprint(project, target) else "stale"


def guarded(project: Project, where: Path, verb: str, run: Callable[[], Outcome], *, ps: Ps = _ps) -> Outcome:
    """Run one Editor launch with the open marker around it; a lock file left by a dead Editor is cleared first.

    Raises :class:`UnityError` when an Editor has the project open: starting a second one would only fail and prove nothing.
    """
    pid = running(project, ps=ps)
    if pid is not None:
        message = f"an Editor (pid {pid}) has {project.root} open; close it before running {verb}"
        raise UnityError(message)
    (project.root / LOCK).unlink(missing_ok=True)
    where.mkdir(parents=True, exist_ok=True)
    marker = where / OPEN
    tries = _tries(marker) + 1
    marker.write_text(json.dumps({"verb": verb, "tries": tries, "at": int(time.time())}), encoding="utf-8")
    outcome = run()
    if (outcome.verdict, outcome.kind) in _SETTLED:
        marker.unlink(missing_ok=True)
    return outcome


def seed(project: Project, source: Path) -> None:
    """Copy a warm ``Library`` folder into ``project`` (copy-on-write where the file system can) under a name Unity ignores, then rename.

    Refuses a source whose project is open or was left mid-launch, and a project that already has a Library.
    """
    if (project.root / "Library").exists():
        message = f"{project.root} already has a Library"
        raise UnityError(message)
    if not source.is_dir() or (source.parent / LOCK).exists() or (source.parent / "Logs" / "yose" / OPEN).exists():
        message = f"{source} is not a Library that can be copied now (missing, open in an Editor, or left mid-launch)"
        raise UnityError(message)
    staging = project.root / "Library.seeding"
    shutil.rmtree(staging, ignore_errors=True)
    copy = ("cp", "-Rc") if platform.system() == "Darwin" else ("cp", "-R", "--reflink=auto")
    done = subprocess.run((*copy, str(source), str(staging)), check=False, capture_output=True, text=True)
    if done.returncode != 0:
        shutil.rmtree(staging, ignore_errors=True)
        message = f"copying {source} failed: {done.stderr.strip()}"
        raise UnityError(message)
    staging.rename(project.root / "Library")


def prepare(editor: Editor, where: Path, timeout: float, *, seed_from: Path | None = None, ps: Ps = _ps) -> Prepared:
    """Bring the slot's Library to ready for its current inputs: seed it when cold, warm it with one launch, stamp it.

    A ready slot is left alone. A slot found suspect twice running has its Library renamed aside (never deleted) and starts
    cold. Only a passing warm writes the stamp; a base that does not compile is reported and stamps nothing.
    """
    project = editor.project
    before = state(project, where, editor.target, ps=ps)
    if before == "busy":
        message = f"an Editor has {project.root} open; the slot cannot be prepared"
        raise UnityError(message)
    if before == "ready":
        return Prepared(before, seeded=False, set_aside="", outcome=None)
    set_aside = ""
    if before == "suspect" and _tries(where / OPEN) >= _GIVE_UP:
        aside = project.root / f"Library.broken-{int(time.time())}"
        (project.root / "Library").rename(aside)
        (where / OPEN).unlink(missing_ok=True)
        set_aside = str(aside)
    (where / READY).unlink(missing_ok=True)
    seeded = False
    if seed_from is not None and not (project.root / "Library").exists():
        seed(project, seed_from)
        seeded = True
    outcome = guarded(project, where, "prepare", lambda: editor.compile(timeout), ps=ps)
    if outcome.ok:
        stamp = {"inputs": fingerprint(project, editor.target), "editor": project.version, "target": editor.target, "proof": outcome.proof}
        (where / READY).write_text(json.dumps(stamp), encoding="utf-8")
    return Prepared(before, seeded=seeded, set_aside=set_aside, outcome=outcome)


def _read(path: Path) -> dict[str, object]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _tries(marker: Path) -> int:
    tries = _read(marker).get("tries", 0)
    return tries if isinstance(tries, int) else 0
