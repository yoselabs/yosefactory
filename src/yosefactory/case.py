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
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from any_lease import Leases

from yosefactory.bootstrap import INPUTS, fingerprint, prepare
from yosefactory.git_env import for_repo
from yosefactory.slots import Lease, NoFreeSlotError, SlotReusedError

if TYPE_CHECKING:
    from collections.abc import Callable

    from yosefactory.bootstrap import Run

__all__ = [
    "Case",
    "CasePool",
    "DriftError",
    "Trial",
    "capture",
    "load",
    "next_number",
    "reserve_number",
    "restore",
    "run_id",
    "save_result",
]

CASES = "cases"
SLOTS = 4  # checkouts a case keeps; a trial takes the first free one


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
    return subprocess.run(("git", *args), cwd=cwd, env=for_repo(), check=True, capture_output=True, text=True).stdout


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


def restore(
    repo: Path, case: Case, *, label: str, root: Path, run: Run | None = None, git: Git = _git, number: int | None = None
) -> tuple[Lease, Trial]:
    """Lease this case's own checkout, put it on the case's commit and prepare it; ``DriftError`` (lease released) if it differs.

    A trial's checkout is a separate repository holding only the case's commit and what led to it, never a worktree of ``repo``: a
    worktree shares branches and objects with the real repository, so an agent could read other trials' work or the later solution.
    The checkout is kept between trials of the same case so installed packages stay; ignored files are not part of the check (the
    environment is pinned by the digest of the bootstrap inputs). Only a checkout with a saved result is reset in place. An
    unfinished checkout is moved under ``kept`` before the slot is reused; its files and repository remain available for collection.
    """
    folder = root / case.id
    number = next_number(root, case) if number is None else reserve_number(root, case, number)
    leases = Leases(folder / "leases")
    for n in range(1, SLOTS + 1):
        name = f"slot-{n}"
        held = leases.try_claim(f"case/{case.id}/{name}", label=label)
        if held is None:
            continue
        lease = Lease(name, folder / "slots" / name, held)
        try:
            _start(folder, lease, number)
            _isolate(repo, case, lease.path, git)
            _check(case, lease.path, git)
            ran = prepare(lease, inputs=case.inputs) if run is None else prepare(lease, run=run, inputs=case.inputs)
            trial = _record(folder, Trial(case.id, number, lease.name, ran))
        except BaseException:
            lease.release()
            raise
        return lease, trial
    raise NoFreeSlotError(())


def _isolate(repo: Path, case: Case, path: Path, git: Git) -> None:
    """Make ``path`` a repository with exactly the case's commit (and its ancestors) checked out, no other ref, no reflog."""
    if not (path / ".git").exists():
        path.mkdir(parents=True, exist_ok=True)
        git(("init", "-q"), path)
    _own_repository(path, git)
    git(("fetch", "-q", "--no-tags", "--no-write-fetch-head", str(repo), case.base), path)
    _own_repository(path, git)
    git(("checkout", "-q", "--detach", "-f", case.base), path)
    _own_repository(path, git)
    git(("reset", "-q", "--hard", case.base), path)
    _own_repository(path, git)
    git(("clean", "-q", "-fd"), path)  # untracked output goes, ignored files (installed packages) stay
    for ref in git(("for-each-ref", "--format=%(refname)"), path).split():
        _own_repository(path, git)
        git(("update-ref", "-d", ref), path)
    _own_repository(path, git)
    git(("reflog", "expire", "--expire=now", "--all"), path)
    _own_repository(path, git)
    git(("gc", "-q", "--prune=now"), path)


def _own_repository(path: Path, git: Git) -> None:
    expected = (path / ".git").resolve()
    try:
        actual = git(("rev-parse", "--absolute-git-dir"), path).strip()
        common = git(("rev-parse", "--path-format=absolute", "--git-common-dir"), path).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        message = f"trial slot {path} must use its own .git directory; cannot identify repository"
        raise ValueError(message) from exc
    if (path / ".git").is_symlink() or not (path / ".git").is_dir() or any(Path(p).resolve() != expected for p in (actual, common)):
        message = f"trial slot {path} must use its own .git directory; git dir={actual}, common dir={common}"
        raise ValueError(message)


def _check(case: Case, path: Path, git: Git) -> None:
    head = git(("rev-parse", "HEAD"), path).strip()
    if head != case.base:
        raise DriftError(found=head, expected=case.base, what="HEAD")
    now = fingerprint({name: _read(path / name) for name in case.inputs})
    if now != case.env:
        raise DriftError(found=now, expected=case.env, what="environment inputs")


def next_number(root: Path, case: Case) -> int:
    """Reserve the next trial number atomically; a failed start or deleted record never releases it.

    Permanent ``NNN.reserve`` files also cover starts that die before writing their trial record. Existing records and results
    count too, so cases captured before reservations were introduced keep their numbering.
    """
    trials = root / case.id / "trials"
    trials.mkdir(parents=True, exist_ok=True)
    numbers = (path.name.partition(".")[0] for path in trials.iterdir())
    number = max((int(n) for n in numbers if n.isdecimal()), default=0) + 1
    while True:
        try:
            (trials / f"{number:03d}.reserve").touch(exist_ok=False)
        except FileExistsError:
            number += 1
        else:
            return number


def reserve_number(root: Path, case: Case, number: int) -> int:
    """Keep an explicit trial's number reserved, including when resuming or re-running it."""
    if number < 1:
        message = "trial number must be positive"
        raise ValueError(message)
    trials = root / case.id / "trials"
    trials.mkdir(parents=True, exist_ok=True)
    (trials / f"{number:03d}.reserve").touch(exist_ok=True)
    return number


def run_id(case: Case, number: int) -> str:
    """The run id of trial ``number``: its own journal key, so a re-run never collides with an earlier trial's entries."""
    return f"case-{case.id}-t{number:03d}"


def save_result(root: Path, case: Case, number: int, result: dict[str, object]) -> Path:
    """Write what a trial's run returned next to its trial record."""
    out = root / case.id / "trials" / f"{number:03d}.result.json"
    out.write_text(json.dumps(result, indent=1, default=str) + "\n", encoding="utf-8")
    return out


class CasePool:
    """What ``run_plan`` needs of a pool (``acquire`` and ``reacquire``), served by one case's isolated checkouts for one trial."""

    def __init__(self, repo: Path, case: Case, *, root: Path, number: int, run: Run | None = None) -> None:
        self._repo, self._case, self._root, self._number, self._run = repo, case, root, number, run

    def acquire(self, base: str, *, label: str) -> Lease:
        """Restore the case; ``base`` must be the case's own commit, anything else is a caller bug."""
        if base != self._case.base:
            message = f"a case runs at its own commit {self._case.base[:12]}, not {base}"
            raise ValueError(message)
        lease, _ = restore(self._repo, self._case, label=label, root=self._root, run=self._run, number=self._number)
        return lease

    def park(self, lease: Lease, label: str, why: str) -> str:  # noqa: ARG002
        """Nothing to park: a trial's checkout is its own and is collected from where it is."""
        return ""

    def shelve(self, lease: Lease, label: str) -> str:  # noqa: ARG002
        """Nothing to save: no other run takes a trial's checkout while it waits."""
        return ""

    def resume(self, name: str, base: str, *, label: str) -> Lease:  # noqa: ARG002
        return self.reacquire(name, label=label)

    def settled(self, label: str) -> None:
        """Nothing was saved."""

    def reacquire(self, name: str, *, label: str) -> Lease:
        """Take back this trial's checkout, or refuse if another trial has taken the slot since."""
        folder = self._root / self._case.id
        path = folder / "slots" / name
        held = Leases(folder / "leases").try_claim(f"case/{self._case.id}/{name}", label=label) if path.is_dir() else None
        if held is None:
            raise NoFreeSlotError(())
        lease = Lease(name, path, held)
        owner = _owner(path)
        if owner != self._number:
            lease.release()
            raise SlotReusedError(name, run_id(self._case, self._number), f"trial {owner or 'unknown'}")
        return lease


def _owner(path: Path) -> int | None:
    marker = path.parent / f"{path.name}.trial"
    text = marker.read_text(encoding="utf-8").strip() if marker.exists() else ""
    return int(text) if text.isdecimal() else None


def _start(folder: Path, lease: Lease, number: int) -> None:
    """Retain unfinished work, then mark ownership before any checkout or bootstrap can fail."""
    path = lease.path
    owner = _owner(path)
    ready = path.parent / f"{path.name}.ready"
    marker = path.parent / f"{path.name}.trial"
    saved = owner is not None and (folder / "trials" / f"{owner:03d}.result.json").is_file()
    if path.exists() and not saved:
        kept = folder / "kept"
        kept.mkdir(parents=True, exist_ok=True)
        destination = Path(tempfile.mkdtemp(prefix=f"trial-{owner or 'unknown'}-", dir=kept))
        path.rename(destination / path.name)
        for metadata in (ready, marker):
            if metadata.exists():
                metadata.rename(destination / metadata.name)
    if not path.exists():
        ready.unlink(missing_ok=True)  # a death between moving the checkout and its marker must not skip bootstrap
    result = folder / "trials" / f"{number:03d}.result.json"
    if result.exists():
        result.replace(result.with_suffix(".previous"))  # an explicit rerun is unsaved until it finishes, the old result stays
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(str(number), encoding="utf-8")


def _record(folder: Path, trial: Trial) -> Trial:
    done = folder / "trials"
    done.mkdir(parents=True, exist_ok=True)
    (done / f"{trial.number:03d}.json").write_text(json.dumps(asdict(trial), indent=1) + "\n", encoding="utf-8")
    return trial


def _blob(repo: Path, commit: str, name: str) -> bytes:
    done = subprocess.run(("git", "show", f"{commit}:{name}"), cwd=repo, env=for_repo(), check=False, capture_output=True)
    return done.stdout if done.returncode == 0 else b""


def _read(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""
