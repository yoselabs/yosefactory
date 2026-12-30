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
SLOTS = 4


class DriftError(Exception):
    def __init__(self, *, what: str, found: str, expected: str) -> None:
        super().__init__(f"slot differs from the case: {what} is {found[:12]}, expected {expected[:12]}")
        self.what = what


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    base: str
    task: str
    env: str
    inputs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Trial:
    case: str
    number: int
    slot: str
    bootstrapped: bool


type Git = Callable[[tuple[str, ...], Path], str]


def case_git(args: tuple[str, ...], cwd: Path) -> str:
    return subprocess.run(("git", *args), cwd=cwd, env=for_repo(), check=True, capture_output=True, text=True).stdout


@dataclass(frozen=True, slots=True, kw_only=True)
class RestoreOptions:
    label: str

    root: Path

    run: Run | None = None

    git: Git = case_git

    number: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CaptureOptions:
    root: Path | None = None

    inputs: tuple[str, ...] = INPUTS

    git: Git = case_git


def capture(repo: Path, ref: str, task: str, options: CaptureOptions = CaptureOptions()) -> Case:
    root = options.root
    inputs = options.inputs
    git = options.git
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

    data = json.loads((root / case_id / "case.json").read_text(encoding="utf-8"))
    return Case(data["id"], data["base"], data["task"], data["env"], tuple(data["inputs"]))


def restore(repo: Path, case: Case, options: RestoreOptions) -> tuple[Lease, Trial]:
    label = options.label
    root = options.root
    run = options.run
    git = options.git
    number = options.number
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
            isolate_checkout(repo, case, lease.path, git)
            _check(case, lease.path, git)
            ran = prepare(lease, inputs=case.inputs) if run is None else prepare(lease, run=run, inputs=case.inputs)
            trial = _record(folder, Trial(case.id, number, lease.name, ran))
        except BaseException:
            lease.release()
            raise
        return lease, trial
    raise NoFreeSlotError(())


def isolate_checkout(repo: Path, case: Case, path: Path, git: Git) -> None:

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
    git(("clean", "-q", "-fd"), path)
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

    if number < 1:
        message = "trial number must be positive"
        raise ValueError(message)
    trials = root / case.id / "trials"
    trials.mkdir(parents=True, exist_ok=True)
    (trials / f"{number:03d}.reserve").touch(exist_ok=True)
    return number


def run_id(case: Case, number: int) -> str:

    return f"case-{case.id}-t{number:03d}"


def save_result(root: Path, case: Case, number: int, result: dict[str, object]) -> Path:

    out = root / case.id / "trials" / f"{number:03d}.result.json"
    out.write_text(json.dumps(result, indent=1, default=str) + "\n", encoding="utf-8")
    return out


class CasePool:
    def __init__(self, repo: Path, case: Case, *, root: Path, number: int, run: Run | None = None) -> None:
        self._repo, self._case, self._root, self._number, self._run = repo, case, root, number, run

    def acquire(self, base: str, *, label: str) -> Lease:

        if base != self._case.base:
            message = f"a case runs at its own commit {self._case.base[:12]}, not {base}"
            raise ValueError(message)
        lease, _ = restore(self._repo, self._case, RestoreOptions(label=label, root=self._root, run=self._run, number=self._number))
        return lease

    def park(self, _lease: Lease, _label: str, _why: str) -> str:

        return ""

    def shelve(self, _lease: Lease, _label: str) -> str:

        return ""

    def resume(self, name: str, _base: str, *, label: str) -> Lease:
        return self.reacquire(name, label=label)

    def settled(self, label: str) -> None:
        pass

    def reacquire(self, name: str, *, label: str) -> Lease:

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
        ready.unlink(missing_ok=True)
    result = folder / "trials" / f"{number:03d}.result.json"
    if result.exists():
        result.replace(result.with_suffix(".previous"))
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
