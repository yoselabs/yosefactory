"""A pool of prepared checkouts (slots) that runs lease one at a time.

A slot is a git worktree under ``<repo>/.yose/slots`` (ignored by git locally) kept between runs, so a run reuses its installed
dependencies and warm caches instead of building them again. A lease is a kernel lock (``any-lease``): two runs never hold one
slot, and a holder that dies frees it. A slot with leftovers is blocked, never cleaned: it may hold work worth keeping.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Self

import git_porcelain
from any_lease import Held, Leases

from yosefactory import writers

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["Blocked", "Lease", "NoFreeSlotError", "Pool", "SlotReusedError", "SlotStatus"]

SLOTS = Path(".yose") / "slots"
_LEASES = Path(".yose") / "leases"


class NoFreeSlotError(Exception):
    """Every slot is leased or blocked; ``blocked`` carries what a person must look at."""

    def __init__(self, blocked: tuple[Blocked, ...]) -> None:
        super().__init__(f"no free slot ({len(blocked)} blocked)")
        self.blocked = blocked


@dataclass(frozen=True, slots=True)
class Blocked:
    """A slot with leftovers: which files, and a prompt to paste into Claude Code at its path."""

    name: str
    path: Path
    files: tuple[str, ...]

    @property
    def prompt(self) -> str:
        listed = ", ".join(self.files[:10])
        return f"Open {self.path}. It has leftovers from an earlier run ({listed}). Decide what to keep, commit or delete so it is clean."


class SlotReusedError(NoFreeSlotError):
    """The slot a run recorded was leased by another run since, so the run cannot be resumed in it."""

    def __init__(self, slot: str, run: str, last: str) -> None:
        super().__init__(())
        self.args = (f"{slot} was leased by {last or 'another run'} after {run} left it; {run} cannot resume there",)
        self.slot = slot
        self.last = last


@dataclass(frozen=True, slots=True)
class SlotStatus:
    name: str
    path: Path
    state: str  # free | leased (a run holds it, or a dead run's process is still alive in it) | blocked
    files: tuple[str, ...]


class Lease:
    """A slot held for one run; ``release`` (or leaving the ``with``) frees it."""

    def __init__(self, name: str, path: Path, held: Held) -> None:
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
    """The slots of one repository. ``ambient`` is the environment git starts from, read once by the caller.

    Git runs hardened (no hook, no fsmonitor): an agent in a slot can write the config and hooks the slots share.
    """

    def __init__(self, repo: Path, ambient: Mapping[str, str], *, root: Path | None = None) -> None:
        self._repo_path = repo
        self._ambient = {**ambient, **git_porcelain.hardened_env(ambient)}
        self._repo = git_porcelain.RealRepo(repo, ambient=self._ambient)
        self._root = root if root is not None else repo / SLOTS
        self._leases = Leases(repo / _LEASES)

    def ensure(self, count: int, base: str) -> tuple[str, ...]:
        """Make slots ``slot-1`` .. ``slot-<count>`` at ``base`` where they do not exist; returns every slot name.

        A slot git lost track of is healed: a folder that is gone is added again, and a folder whose checkout record is
        gone is attached to a new one with its files untouched, so what differs from ``base`` blocks it like any leftover.
        """
        self._repo.exclude_locally([".yose/"])
        names = tuple(f"slot-{n}" for n in range(1, count + 1))
        for name in names:
            path = self._root / name
            if self._is_checkout(path):
                continue
            self._root.mkdir(parents=True, exist_ok=True)
            self._repo.prune_worktrees()  # a registration whose folder is gone refuses the add
            if path.is_dir() and any(path.iterdir()):
                self._reattach(path, base)
            else:
                self._repo.add_worktree(path, base)
        return names

    def _is_checkout(self, path: Path) -> bool:
        """Whether ``path`` is its own checkout. Without a valid ``.git`` git answers for the repository around the slot."""
        if not path.is_dir():
            return False
        top = self._git(path, "rev-parse", "--show-toplevel")
        return top.returncode == 0 and Path(top.stdout.strip()).resolve() == path.resolve()

    def _reattach(self, path: Path, base: str) -> None:
        """Give the files in ``path`` a checkout record at ``base`` without touching them: nothing is deleted or rewritten.

        A ``.git`` that is a folder is not ours to replace; the slot is left as it is for a person to look at.
        """
        pointer = path / ".git"
        if pointer.is_dir():
            return
        spare = self._root / f".heal-{path.name}"
        self._git(self._repo_path, "worktree", "add", "-q", "--detach", "--no-checkout", "--", str(spare), base, check=True)
        (spare / ".git").replace(pointer)  # the stale pointer names a record that no longer exists
        spare.rmdir()
        self._git(self._repo_path, "worktree", "repair", str(path), check=True)
        self._git(path, "reset", "-q", check=True)  # index at the base, files as found: the difference reads as leftovers
        self._repo.invalidate()

    def _git(self, cwd: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
        return subprocess.run(("git", *args), cwd=cwd, check=check, capture_output=True, text=True, env=dict(self._ambient))

    def status(self) -> tuple[SlotStatus, ...]:
        """Every slot as it is now: leased, blocked (with files), or free. A blocked slot reads free again once it is clean."""
        out: list[SlotStatus] = []
        for path in sorted(p for p in self._root.glob("slot-*") if p.is_dir()):
            name = path.name
            if self._leases.probe_claim(f"slot/{name}").held or writers.alive(path):
                out.append(SlotStatus(name, path, "leased", ()))  # held by a run, or a dead run's process still works in it
                continue
            files = self._leftovers(path)
            out.append(SlotStatus(name, path, "blocked" if files else "free", files))
        return tuple(out)

    def held(self, name: str) -> bool:
        """Whether a living runner holds the lease of ``name`` right now (a dead run's leftover process does not count)."""
        return self._leases.probe_claim(f"slot/{name}").held

    def acquire(self, base: str, *, label: str) -> Lease:
        """Lease the first free clean slot and move it to ``base``; blocked ones are skipped, never cleaned."""
        blocked: list[Blocked] = []
        for slot in self.status():
            if slot.state == "blocked":
                blocked.append(Blocked(slot.name, slot.path, slot.files))
            elif slot.state == "free":
                held = self._leases.try_claim(f"slot/{slot.name}", label=label)
                if held is None:
                    continue  # another run took it between the status read and now
                files = self._leftovers(slot.path)
                if files:  # became dirty before we got the lock
                    held.release()
                    blocked.append(Blocked(slot.name, slot.path, files))
                    continue
                try:
                    # Detached at the base: a reset would move the branch the last run left checked out, and drop its commits.
                    self._repo.worktree(slot.path).checkout(str(self._repo.commit(base)))
                    self._owner(slot.name).write_text(label, encoding="utf-8")
                except BaseException:
                    held.release()
                    raise
                return Lease(slot.name, slot.path, held)
        raise NoFreeSlotError(tuple(blocked))

    def reacquire(self, name: str, *, label: str) -> Lease:
        """Take back the slot ``name`` as it was left, for a resumed run: no reset, and its own leftovers do not block it.

        Raises :class:`NoFreeSlotError` when the slot is gone or another run holds it, and :class:`SlotReusedError` when
        another run leased it since: the work this run left there is no longer what the slot holds.
        """
        path = self._root / name
        held = self._leases.try_claim(f"slot/{name}", label=label) if path.is_dir() else None
        if held is None:
            raise NoFreeSlotError(())
        owner = self._owner(name)
        last = owner.read_text(encoding="utf-8") if owner.is_file() else ""
        if last != label:
            held.release()
            raise SlotReusedError(name, label, last)
        writers.stop(path)  # what this run's dead runner left running would write beside the nodes about to run again
        return Lease(name, path, held)

    def _owner(self, name: str) -> Path:
        """Where the label of the run that last took a fresh lease of ``name`` is kept, beside the slot."""
        return self._root / f"{name}.owner"

    def park(self, lease: Lease, label: str, why: str) -> str:
        """Commit what an ended run left in its slot to the branch ``yose/parked/<label>`` and return that name; "" when clean.

        A run that ended (done, failed or stuck) will not come back for its leftovers, and a slot with leftovers is blocked
        for every later run. Nothing is thrown away: tracked edits and untracked files are all in the commit, on a branch
        of their own, and the next lease starts detached at its base. Hooks do not run. When the commit cannot be made
        the slot is left as it is, blocked, for a person to look at.
        """
        if not self._leftovers(lease.path):
            return ""
        branch = f"yose/parked/{label}"
        git = ("git", "-c", "user.name=yose", "-c", "user.email=yose@localhost", "-c", "core.hooksPath=/dev/null")
        steps = (
            ("checkout", "-q", "-B", branch),
            ("add", "-A"),
            ("commit", "-q", "--no-verify", "-m", f"Parked: left by run {label} ({why})"),
        )
        try:
            for args in steps:
                subprocess.run((*git, *args), cwd=lease.path, check=True, capture_output=True, env=dict(self._ambient))
        except (subprocess.CalledProcessError, OSError):
            return ""
        return branch

    def _leftovers(self, path: Path) -> tuple[str, ...]:
        dirty = self._repo.worktree(path).dirty()
        return tuple(dirty.tracked) + tuple(sorted(set(dirty.untracked) - dirty.base_ignored))
