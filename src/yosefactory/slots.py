"""A pool of prepared checkouts (slots) that runs lease one at a time.

A slot is a git worktree under ``<repo>/.yose/slots`` (ignored by git locally) kept between runs, so a run reuses its installed
dependencies and warm caches instead of building them again. A lease is a kernel lock (``any-lease``): two runs never hold one
slot, and a holder that dies frees it. A slot with leftovers is blocked, never cleaned: it may hold work worth keeping.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Self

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
        repo = repo.resolve()  # git records real paths (macOS: /tmp is /private/tmp); a slot is named the way git names it
        self._repo_path = repo
        ambient = for_repo(ambient)
        self._ambient = {**ambient, **git_porcelain.hardened_env(ambient)}
        self._repo = git_porcelain.RealRepo(repo, ambient=self._ambient)
        self._root = root if root is not None else repo / SLOTS
        self._leases = Leases(repo / _LEASES)
        self._setting_up = False

    def ensure(self, count: int, base: str) -> tuple[str, ...]:
        """Make slots ``slot-1`` .. ``slot-<count>`` at ``base`` where they do not exist; returns every slot name.

        A slot git lost track of is healed: a folder that is gone is added again, and a folder whose checkout record is
        gone is attached to a new one with its files untouched, so what differs from ``base`` blocks it like any leftover.
        """
        names = tuple(f"slot-{n}" for n in range(1, count + 1))
        with self.setting_up():  # two starts at once would both add the same checkout, and git would refuse one or both
            self._repo.exclude_locally([".yose/"])
            for name in names:
                path = self._root / name
                if self._is_checkout(path):
                    continue
                self._root.mkdir(parents=True, exist_ok=True)
                if path.is_dir() and any(path.iterdir()):
                    self._reattach(path, base)
                else:
                    self._forget(path)  # a registration whose folder is gone (``.yose`` was deleted) refuses the add
                    self._repo.add_worktree(path, base)
        return names

    @contextlib.contextmanager
    def setting_up(self, wait_s: float = _SETUP_WAIT_S) -> Generator[None]:
        """Hold the pool's one setup lock: whoever fetches or makes slots in this repository does it alone.

        Taken again by the holder itself it is a no-op. A start that cannot get it within ``wait_s`` raises
        :class:`NoFreeSlotError`: another start has been setting up for that long.
        """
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
        """The run's own lock, held by the one process that runs it; ``None`` when another process holds it (the run is going)."""
        # Not ``run/<id>``: that key is the loop's, held by the process that starts this one.
        return self._leases.try_claim(f"runner/{run_id}", label=str(os.getpid()))

    def slot_of(self, run_id: str) -> str:
        """The slot a living runner holds for ``run_id``, by the slots' own notes; "" when none says so (it has not leased yet)."""
        names = sorted(p.name for p in self._root.glob("slot-*") if p.is_dir())
        return next((name for name in names if self._last(name) == run_id and self.held(name)), "")

    def _forget(self, path: Path) -> None:
        """Drop git's record of the slot at ``path`` when its folder is gone. Only this one path: a missing checkout that is
        not the factory's slot is somebody else's to clear, and a locked one stays (git refuses, and so does the add)."""
        if not path.exists():
            self._probe(self._repo_path, "worktree", "remove", "--force", "--", str(path))
            self._repo.invalidate()

    def _is_checkout(self, path: Path) -> bool:
        """Whether ``path`` is its own checkout. Without a valid ``.git`` git answers for the repository around the slot."""
        if not path.is_dir():
            return False
        top = self._probe(path, "rev-parse", "--show-toplevel")
        return top.returncode == 0 and Path(top.stdout.strip()).resolve() == path.resolve()

    def _reattach(self, path: Path, base: str) -> None:
        """Give the files in ``path`` a checkout record at ``base`` without touching them: nothing is deleted or rewritten.

        A ``.git`` that is a folder is not ours to replace; the slot is left as it is for a person to look at.
        """
        pointer = path / ".git"
        if pointer.is_dir():
            return
        spare = self._root / f".heal-{path.name}"
        self._probe(self._repo_path, "worktree", "add", "-q", "--detach", "--no-checkout", "--", str(spare), base, check=True)
        (spare / ".git").replace(pointer)  # the stale pointer names a record that no longer exists
        spare.rmdir()
        self._probe(self._repo_path, "worktree", "repair", str(path), check=True)
        self._probe(path, "reset", "-q", check=True)  # index at the base, files as found: the difference reads as leftovers
        self._repo.invalidate()

    def _probe(self, cwd: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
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
        """Lease the first free clean slot and move it to ``base``; blocked ones are skipped, never cleaned.

        A slot git cannot move to the base, or that is not clean once it is there, is given back and counted as blocked:
        the next free slot is tried. A ``base`` that names no commit raises git's error.
        """
        blocked: list[Blocked] = []
        # A slot a waiting run left is offered last: the dependencies it installed there are not in what it saved.
        for slot in sorted(self.status(), key=lambda s: self._has(f"refs/heads/yose/waiting/{self._last(s.name)}")):
            if slot.state == "blocked":
                blocked.append(Blocked(slot.name, slot.path, slot.files))
            elif slot.state == "free":
                held = self._leases.try_claim(f"slot/{slot.name}", label=label)
                if held is None:
                    continue  # another run took it between the status read and now
                try:
                    files = self._leftovers(slot.path)  # may have become dirty before we got the lock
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
        """Detach the slot at ``commit``; returns why it cannot be leased: git's refusal, or what is left over there. Empty when clean.

        Detached: a reset would move the branch the last run left checked out, and drop its commits.
        """
        try:
            self._repo.worktree(path).checkout(commit)
        except git_porcelain.GitError as exc:  # e.g. the ``index.lock`` of a git that was killed in this slot
            return (f"git cannot check it out: {' '.join(str(exc).split())[:200]}",)
        return self._leftovers(path)  # e.g. the folder of a nested repository, which the checkout leaves behind

    def reacquire(self, name: str, *, label: str) -> Lease:
        """Take back the slot ``name`` as it was left, for a resumed run: no reset, and its own leftovers do not block it.

        Raises :class:`NoFreeSlotError` when the slot is gone or another run holds it, and :class:`SlotReusedError` when
        another run leased it since: the work this run left there is no longer what the slot holds.
        """
        path = self._root / name
        held = self._leases.try_claim(f"slot/{name}", label=label) if path.is_dir() else None
        if held is None:
            raise NoFreeSlotError(())
        last = self._last(name)
        if last != label:
            held.release()
            raise SlotReusedError(name, label, last)
        writers.stop(path)  # what this run's dead runner left running would write beside the nodes about to run again
        return Lease(name, path, held)

    def _owner(self, name: str) -> Path:
        """Where the label of the run that last took a fresh lease of ``name`` is kept, beside the slot."""
        return self._root / f"{name}.owner"

    def _last(self, name: str) -> str:
        owner = self._owner(name)
        return owner.read_text(encoding="utf-8") if owner.is_file() else ""

    def park(self, lease: Lease, label: str, why: str) -> str:
        """Commit what an ended run left in its slot to the branch ``yose/parked/<label>`` and return that name; "" when clean.

        A run that ended (done, failed or stuck) will not come back for its leftovers, and a slot with leftovers is blocked
        for every later run. Nothing is thrown away: tracked edits and untracked files are all in the commit, on a branch
        of their own, and the next lease starts detached at its base. A nested repository (a folder with its own ``.git``) is
        parked as its files, not as a link to a commit only that folder has; its ``.git`` stays in the slot. Hooks do not run.
        When the commit cannot be made the slot is left as it is, blocked, for a person to look at.
        """
        if not self._leftovers(lease.path):
            return ""
        branch = f"yose/parked/{label}"
        try:
            self._git(lease.path, "checkout", "-q", "-B", branch)
            self._stage(lease.path, None)
            self._git(lease.path, "commit", "-q", "--no-verify", "-m", f"Parked: left by run {label} ({why})")
        except (subprocess.CalledProcessError, OSError):
            return ""
        return branch

    def shelve(self, lease: Lease, label: str) -> str:
        """Save what a waiting run has in its slot as one commit on ``yose/waiting/<label>`` and leave the slot clean; "" on failure.

        A run that waits (for quota, for its owner) gives its lease back, maybe for a night, and any other run may take the
        slot meanwhile. The commit holds every tracked edit and untracked file on top of the run's own ``HEAD`` and names the
        branch that was checked out, so :meth:`resume` can put the work back in any slot. The branch appears only once the
        commit is whole (it is built beside the slot's index), so a kill at any point loses nothing. Files git ignores
        (installed dependencies, caches) are not in it: they stay in this slot and are there again only when the run gets
        this slot back, which :meth:`acquire` favours by offering it to other runs last. When the commit cannot be made the
        slot is left as it is: blocked if it has leftovers, for this run to come back to.
        """
        branch = f"yose/waiting/{label}"
        try:
            head = self._git(lease.path, "symbolic-ref", "-q", "HEAD", check=False).decode().strip()
            with tempfile.TemporaryDirectory() as tmp:
                index = str(Path(tmp) / "index")
                self._stage(lease.path, index)
                tree = self._git(lease.path, "write-tree", index=index).decode().strip()
            message = f"Waiting: the work of run {label}\n\nhead: {head}"
            commit = self._git(lease.path, "commit-tree", tree, "-p", "HEAD", "-m", message).decode().strip()
            self._git(lease.path, "update-ref", f"refs/heads/{branch}", commit)
        except (subprocess.CalledProcessError, OSError):
            return ""
        with contextlib.suppress(subprocess.CalledProcessError, OSError):  # saved all the same: the slot stays blocked for this run
            self._git(lease.path, "checkout", "-q", "-f", "--detach", commit)  # clean: the slot now holds exactly the commit
        return branch

    def resume(self, name: str, base: str, *, label: str) -> Lease:
        """The slot for a run that comes back: ``name`` as it was left, or, after a wait, any slot with the saved work put back.

        A run that did not wait (its runner died) gets :meth:`reacquire`, unchanged. A run with work saved by :meth:`shelve`
        gets its own slot when no other run took it, else a fresh one at ``base``; the saved commit's files are laid out as
        uncommitted work on the run's own ``HEAD``, on the branch it had checked out. Doing it twice gives the same slot, so
        the saved branch is kept until the caller has recorded the slot and calls :meth:`settled`.
        """
        saved = f"refs/heads/yose/waiting/{label}"
        if not self._has(saved):
            return self.reacquire(name, label=label)
        try:
            lease = self.reacquire(name, label=label)
        except NoFreeSlotError:  # taken by another run since, or gone
            lease = self.acquire(base, label=label)
        try:
            head = self._git(lease.path, "log", "-1", "--format=%b", saved).decode().strip().removeprefix("head:").strip()
            parent = self._git(lease.path, "rev-parse", f"{saved}^").decode().strip()
            self._git(lease.path, "checkout", "-q", "-f", "--detach", saved)
            self._git(lease.path, "reset", "-q", "--mixed", parent)
            if head and self._git(lease.path, "rev-parse", "-q", "--verify", head, check=False).decode().strip() == parent:
                self._git(lease.path, "symbolic-ref", "HEAD", head)
        except BaseException:
            lease.release()
            raise
        return lease

    def settled(self, label: str) -> None:
        """Drop the work :meth:`shelve` saved for ``label``: the run has it in its slot again and the slot is recorded."""
        self._git(self._repo_path, "update-ref", "-d", f"refs/heads/yose/waiting/{label}", check=False)

    def _has(self, ref: str) -> bool:
        done = subprocess.run(
            ("git", "rev-parse", "-q", "--verify", ref), cwd=self._repo_path, capture_output=True, env=self._ambient, check=False
        )
        return done.returncode == 0

    def _git(self, cwd: Path, *args: str, stdin: bytes | None = None, index: str | None = None, check: bool = True) -> bytes:
        """Git as the factory, with no hooks; ``index`` names another index file than the checkout's own."""
        git = ("git", "-c", "user.name=yose", "-c", "user.email=yose@localhost", "-c", "core.hooksPath=/dev/null")
        env = {**self._ambient, "GIT_INDEX_FILE": index} if index else dict(self._ambient)
        return subprocess.run((*git, *args), cwd=cwd, check=check, capture_output=True, env=env, input=stdin).stdout

    def _stage(self, path: Path, index: str | None) -> None:
        """Put every tracked edit and untracked file of ``path`` in the index; a nested repository goes in as its files."""
        self._git(path, "add", "-A", index=index)
        added = self._git(path, "diff", "--cached", "--raw", "-z", "--no-renames", "--diff-filter=A", "HEAD", index=index).split(b"\0")
        for meta, name in zip(added[::2], added[1::2], strict=False):
            if meta.split()[1] == b"160000":  # a nested repository: ``add -A`` recorded a link to it, not its files
                files = self._git(path / os.fsdecode(name), "ls-files", "-co", "-z")
                self._git(path, "rm", "-q", "-f", "--cached", "--", os.fsdecode(name), index=index)
                paths = b"".join(name + b"/" + f + b"\0" for f in files.split(b"\0") if f)
                self._git(path, "update-index", "--add", "-z", "--stdin", stdin=paths, index=index)

    def _leftovers(self, path: Path) -> tuple[str, ...]:
        dirty = self._repo.worktree(path).dirty()
        return tuple(dirty.tracked) + tuple(sorted(set(dirty.untracked) - dirty.base_ignored))
