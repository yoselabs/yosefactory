"""A case: one frozen task that can run again from the same commit, the same task text and the same prepared environment.

An experiment compares workflows on the same case, so a run must start from an identical place. ``capture`` freezes the inputs once
(commit, task text, a digest of the files the repo's bootstrap reads) and writes them under ``<repo>/.yose/cases``. ``restore`` leases
a slot, puts it on the commit, refuses it when the environment inputs differ from the frozen ones, prepares it, and writes a numbered
trial record. What a case cannot freeze is the hosted model: trials record that, they do not promise it.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from yosefactory.bootstrap import INPUTS, fingerprint, prepare

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.bootstrap import Run
    from yosefactory.slots import Lease, Pool

__all__ = ["Case", "DriftError", "Trial", "capture", "load", "restore"]

CASES = "cases"


class DriftError(Exception):
    """The slot does not match the frozen case; ``what`` names the difference."""

    def __init__(self, *, what: str, found: str, expected: str) -> None:
        super().__init__(f"slot differs from the case: {what} is {found[:12]}, expected {expected[:12]}")
        self.what = what


@dataclass(frozen=True, slots=True)
class Case:
    """The frozen inputs of one task: ``base`` is a full commit id, ``env`` the digest of the bootstrap input files at that commit."""

    id: str
    base: str
    task: str
    env: str
    inputs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Trial:
    """One start of a case: its number, the slot it ran in and whether bootstrap had to run to prepare it."""

    case: str
    number: int
    slot: str
    bootstrapped: bool


type Git = Callable[[tuple[str, ...], Path], str]


def _git(args: tuple[str, ...], cwd: Path) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True).stdout


def capture(repo: Path, ref: str, task: str, *, root: Path | None = None, inputs: tuple[str, ...] = INPUTS, git: Git = _git) -> Case:
    """Freeze ``ref`` (resolved to a full commit id), ``task`` and the bootstrap inputs at that commit; the id is their digest."""
    base = git(("rev-parse", "--verify", f"{ref}^{{commit}}"), repo).strip()
    files = {name: _blob(repo, base, name) for name in inputs}
    env = fingerprint(files)
    ident = hashlib.sha256(json.dumps([base, task, env], ensure_ascii=False).encode()).hexdigest()[:12]
    case = Case(ident, base, task, env, inputs)
    folder = (root if root is not None else repo / ".yose" / CASES) / ident
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "case.json").write_text(json.dumps(asdict(case), indent=1) + "\n", encoding="utf-8")
    return case


def load(case_id: str, *, root: Path) -> Case:
    """Read a captured case back; the ``root`` is the folder ``capture`` wrote under."""
    data = json.loads((root / case_id / "case.json").read_text(encoding="utf-8"))
    return Case(data["id"], data["base"], data["task"], data["env"], tuple(data["inputs"]))


def restore(pool: Pool, case: Case, *, label: str, root: Path, run: Run | None = None, git: Git = _git) -> tuple[Lease, Trial]:
    """Lease a clean slot at the case's commit and prepare it; raise ``DriftError`` (slot released) if it does not match the case.

    Ignored files a slot keeps between runs (installed packages, caches) are not part of the check: the environment is pinned by the
    digest of the bootstrap inputs, so a lock file change is caught and a stale cache is not.
    """
    lease = pool.acquire(case.base, label=label)
    try:
        _check(case, lease.path, git)
        ran = prepare(lease, inputs=case.inputs) if run is None else prepare(lease, run=run, inputs=case.inputs)
        trial = _record(root / case.id, Trial(case.id, 0, lease.name, ran))
    except BaseException:
        lease.release()
        raise
    return lease, trial


def _check(case: Case, path: Path, git: Git) -> None:
    head = git(("rev-parse", "HEAD"), path).strip()
    if head != case.base:
        raise DriftError(found=head, expected=case.base, what="HEAD")
    now = fingerprint({name: _read(path / name) for name in case.inputs})
    if now != case.env:
        raise DriftError(found=now, expected=case.env, what="environment inputs")


def _record(folder: Path, trial: Trial) -> Trial:
    done = folder / "trials"
    done.mkdir(parents=True, exist_ok=True)
    number = len(list(done.glob("*.json"))) + 1
    out = Trial(trial.case, number, trial.slot, trial.bootstrapped)
    (done / f"{number:03d}.json").write_text(json.dumps(asdict(out), indent=1) + "\n", encoding="utf-8")
    return out


def _blob(repo: Path, commit: str, name: str) -> bytes:
    done = subprocess.run(("git", "show", f"{commit}:{name}"), cwd=repo, check=False, capture_output=True)
    return done.stdout if done.returncode == 0 else b""


def _read(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""
