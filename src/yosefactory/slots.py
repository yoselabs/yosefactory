from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self

import git_porcelain
from any_lease import Held, Leases

from yosefactory import writers
from yosefactory.git_env import for_repo

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

__all__ = ["Blocked", "Lease", "NoFreeSlotError", "Pool", "SlotReusedError", "SlotStatus"]

SLOTS = Path(".yose") / "slots"
_LEASES = Path(".yose") / "leases"
_SETUP = "pool/setup"
_SETUP_WAIT_S = 300.0
_IDENTITY = {
    "GIT_AUTHOR_NAME": "yose",
    "GIT_AUTHOR_EMAIL": "yose@localhost",
    "GIT_COMMITTER_NAME": "yose",
    "GIT_COMMITTER_EMAIL": "yose@localhost",
}


class NoFreeSlotError(Exception):
    def __init__(self, blocked: tuple[Blocked, ...]) -> None:
        super().__init__(f"no free slot ({len(blocked)} blocked)")
        self.blocked = blocked


@dataclass(frozen=True, slots=True)
class Blocked:
    name: str
    path: Path
    files: tuple[str, ...]

    @property
    def prompt(self) -> str:
        listed = ", ".join(self.files[:10])
        return f"Open {self.path}. It has leftovers from an earlier run ({listed}). Decide what to keep, commit or delete so it is clean."


class SlotReusedError(NoFreeSlotError):
    def __init__(self, slot: str, run: str, last: str) -> None:
        super().__init__(())
        self.args = (f"{slot} was leased by {last or 'another run'} after {run} left it; {run} cannot resume there",)
        self.slot = slot
        self.last = last


@dataclass(frozen=True, slots=True)
class SlotStatus:
    name: str
    path: Path
    state: str
    files: tuple[str, ...]


class Releasable(Protocol):
    def release(self) -> None: ...


class Lease:
    def __init__(self, name: str, path: Path, held: Releasable) -> None:
        self.name = name
        self.path = path
        self._held = held

    def release(self) -> None:
        self._held.release()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.release()


class Pool:
    def __init__(self, repo: Path, ambient: Mapping[str, str], *, root: Path | None = None) -> None:
        repo = repo.resolve()
        self._repo_path = repo
        ambient = for_repo(ambient)
        self.ambient = {**ambient, **git_porcelain.hardened_env(ambient)}
        self._repo = git_porcelain.RealRepo(repo, ambient=self.ambient)
        self._root = root if root is not None else repo / SLOTS
        self._leases = Leases(repo / _LEASES)
        self._setting_up = False

    def ensure(self, count: int, base: str) -> tuple[str, ...]:

        names = tuple(f"slot-{n}" for n in range(1, count + 1))
        with self.setting_up():
            self._repo.exclude_locally([".yose/"])
            for name in names:
                path = self._root / name
                if self._is_checkout(path):
                    continue
                self._root.mkdir(parents=True, exist_ok=True)
                if path.is_dir() and any(path.iterdir()):
                    self._reattach(path, base)
                else:
                    self._forget(path)
                    self._repo.add_worktree(path, base)
        return names

    @contextlib.contextmanager
    def setting_up(self, wait_s: float = _SETUP_WAIT_S) -> Generator[None]:

        if self._setting_up:
            yield
            return
        deadline = time.monotonic() + wait_s
        held = self._leases.try_claim(_SETUP, label=str(os.getpid()))
        while held is None:
            if time.monotonic() >= deadline:
                raise NoFreeSlotError(())
            time.sleep(0.05)
            held = self._leases.try_claim(_SETUP, label=str(os.getpid()))
        self._setting_up = True
        try:
            yield
        finally:
            self._setting_up = False
            held.release()

    def claim_run(self, run_id: str) -> Held | None:

        return self._leases.try_claim(f"runner/{run_id}", label=str(os.getpid()))

    def slot_of(self, run_id: str) -> str:

        names = sorted(p.name for p in self._root.glob("slot-*") if p.is_dir())
        return next((name for name in names if self._last(name) == run_id and self.held(name)), "")

    def _forget(self, path: Path) -> None:

        if not path.exists():
            self._probe(self._repo_path, "worktree", "remove", "--force", "--", str(path))
            self._repo.invalidate()

    def _is_checkout(self, path: Path) -> bool:

        if not path.is_dir():
            return False
        top = self._probe(path, "rev-parse", "--show-toplevel")
        return top.returncode == 0 and Path(top.stdout.strip()).resolve() == path.resolve()

    def _reattach(self, path: Path, base: str) -> None:

        pointer = path / ".git"
        if pointer.is_dir():
            return
        spare = self._root / f".heal-{path.name}"
        self._probe(self._repo_path, "worktree", "add", "-q", "--detach", "--no-checkout", "--", str(spare), base, check=True)
        (spare / ".git").replace(pointer)
        spare.rmdir()
        self._probe(self._repo_path, "worktree", "repair", str(path), check=True)
        self._probe(path, "reset", "-q", check=True)
        self._repo.invalidate()

    def _probe(self, cwd: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
        return subprocess.run(("git", *args), cwd=cwd, check=check, capture_output=True, text=True, env=dict(self.ambient))

    def status(self) -> tuple[SlotStatus, ...]:

        out: list[SlotStatus] = []
        for path in sorted(p for p in self._root.glob("slot-*") if p.is_dir()):
            name = path.name
            if self._leases.probe_claim(f"slot/{name}").held or writers.alive(path):
                out.append(SlotStatus(name, path, "leased", ()))
                continue
            files = self._leftovers(path)
            out.append(SlotStatus(name, path, "blocked" if files else "free", files))
        return tuple(out)

    def held(self, name: str) -> bool:

        return self._leases.probe_claim(f"slot/{name}").held

    def acquire(self, base: str, *, label: str) -> Lease:

        blocked: list[Blocked] = []

        for slot in sorted(self.status(), key=lambda s: self._has(f"refs/heads/yose/waiting/{self._last(s.name)}")):
            if slot.state == "blocked":
                blocked.append(Blocked(slot.name, slot.path, slot.files))
            elif slot.state == "free":
                held = self._leases.try_claim(f"slot/{slot.name}", label=label)
                if held is None:
                    continue
                try:
                    files = self._leftovers(slot.path)
                    if not files:
                        files = self._move(slot.path, str(self._repo.commit(base)))
                    if not files:
                        self._owner(slot.name).write_text(label, encoding="utf-8")
                except BaseException:
                    held.release()
                    raise
                if files:
                    held.release()
                    blocked.append(Blocked(slot.name, slot.path, files))
                    continue
                return Lease(slot.name, slot.path, held)
        raise NoFreeSlotError(tuple(blocked))

    def _move(self, path: Path, commit: str) -> tuple[str, ...]:

        try:
            self._repo.worktree(path).checkout(commit)
        except git_porcelain.GitError as exc:
            return (f"git cannot check it out: {' '.join(str(exc).split())[:200]}",)
        return self._leftovers(path)

    def reacquire(self, name: str, *, label: str) -> Lease:

        path = self._root / name
        held = self._leases.try_claim(f"slot/{name}", label=label) if path.is_dir() else None
        if held is None:
            raise NoFreeSlotError(())
        last = self._last(name)
        if last != label:
            held.release()
            raise SlotReusedError(name, label, last)
        writers.stop(path)
        return Lease(name, path, held)

    def _owner(self, name: str) -> Path:

        return self._root / f"{name}.owner"

    def _last(self, name: str) -> str:
        owner = self._owner(name)
        return owner.read_text(encoding="utf-8") if owner.is_file() else ""

    def park(self, lease: Lease, label: str, why: str) -> str:

        if not self._leftovers(lease.path):
            return ""
        branch = f"yose/parked/{label}"
        try:
            self.git_command(lease.path, "checkout", "-q", "-B", branch)
            self._stage(lease.path, None)
            self.git_command(lease.path, "commit", "-q", "--no-verify", "-m", f"Parked: left by run {label} ({why})")
        except (subprocess.CalledProcessError, OSError):
            return ""
        return branch

    def shelve(self, lease: Lease, label: str) -> str:

        branch = f"yose/waiting/{label}"
        try:
            commit = self._waiting_commit(lease, label, branch)
        except (subprocess.CalledProcessError, OSError):
            return ""
        with contextlib.suppress(subprocess.CalledProcessError, OSError):
            self.git_command(lease.path, "checkout", "-q", "-f", "--detach", commit)
        return branch

    def resume(self, name: str, base: str, *, label: str) -> Lease:

        saved = f"refs/heads/yose/waiting/{label}"
        if not self._has(saved):
            return self.reacquire(name, label=label)
        try:
            lease = self.reacquire(name, label=label)
        except NoFreeSlotError:
            lease = self.acquire(base, label=label)
        try:
            self._restore_waiting(lease, saved)
        except BaseException:
            lease.release()
            raise
        return lease

    def _waiting_commit(self, lease: Lease, label: str, branch: str) -> str:
        head = self.git_command(lease.path, "symbolic-ref", "-q", "HEAD", check=False).decode().strip()
        with tempfile.TemporaryDirectory() as tmp:
            index = str(Path(tmp) / "index")
            self._stage(lease.path, index)
            tree = self.git_command(lease.path, "write-tree", index=index).decode().strip()
        message = f"Waiting: the work of run {label}\n\nhead: {head}"
        commit = self.git_command(lease.path, "commit-tree", tree, "-p", "HEAD", "-m", message).decode().strip()
        self.git_command(lease.path, "update-ref", f"refs/heads/{branch}", commit)
        return commit

    def _restore_waiting(self, lease: Lease, saved: str) -> None:
        head = self.git_command(lease.path, "log", "-1", "--format=%b", saved).decode().strip().removeprefix("head:").strip()
        parent = self.git_command(lease.path, "rev-parse", f"{saved}^").decode().strip()
        self.git_command(lease.path, "checkout", "-q", "-f", "--detach", saved)
        self.git_command(lease.path, "reset", "-q", "--mixed", parent)
        if head and self.git_command(lease.path, "rev-parse", "-q", "--verify", head, check=False).decode().strip() == parent:
            self.git_command(lease.path, "symbolic-ref", "HEAD", head)

    def settled(self, label: str) -> None:

        self.git_command(self._repo_path, "update-ref", "-d", f"refs/heads/yose/waiting/{label}", check=False)

    def _has(self, ref: str) -> bool:
        done = subprocess.run(
            ("git", "rev-parse", "-q", "--verify", ref), cwd=self._repo_path, capture_output=True, env=self.ambient, check=False
        )
        return done.returncode == 0

    def git_command(self, cwd: Path, *args: str, stdin: bytes | None = None, index: str | None = None, check: bool = True) -> bytes:

        git = ("git", "-c", "user.name=yose", "-c", "user.email=yose@localhost", "-c", "core.hooksPath=/dev/null")
        env = {**self.ambient, **_IDENTITY, **({"GIT_INDEX_FILE": index} if index else {})}
        return subprocess.run((*git, *args), cwd=cwd, check=check, capture_output=True, env=env, input=stdin).stdout

    def _stage(self, path: Path, index: str | None) -> None:

        self.git_command(path, "add", "-A", index=index)
        added = self.git_command(path, "diff", "--cached", "--raw", "-z", "--no-renames", "--diff-filter=A", "HEAD", index=index).split(
            b"\0"
        )
        for meta, name in zip(added[::2], added[1::2], strict=False):
            if meta.split()[1] == b"160000":
                files = self.git_command(path / os.fsdecode(name), "ls-files", "-co", "-z")
                self.git_command(path, "rm", "-q", "-f", "--cached", "--", os.fsdecode(name), index=index)
                paths = b"".join(name + b"/" + f + b"\0" for f in files.split(b"\0") if f)
                self.git_command(path, "update-index", "--add", "-z", "--stdin", stdin=paths, index=index)

    def _leftovers(self, path: Path) -> tuple[str, ...]:
        dirty = self._repo.worktree(path).dirty()
        return tuple(dirty.tracked) + tuple(sorted(set(dirty.untracked) - dirty.base_ignored))
