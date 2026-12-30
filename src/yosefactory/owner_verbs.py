from __future__ import annotations

import time
from dataclasses import asdict
from pathlib import Path

import verbs

from yosefactory import history, learn, lessons

type Plain = dict[str, object]


class OwnerVerbs:
    @verbs.read(open_world=False, title="What the run history suggests changing, and how each accepted lesson is doing")
    def learn(self, repo: str = ".") -> Plain:
        """Count repeated causes in ``repo``'s run history and list at most a few proposals; nothing is written or changed."""
        root = Path(repo).resolve()
        return learn.report(history.read(root / learn.HISTORY), lessons.load(root / learn.LESSONS), time.time())

    @verbs.write(destructive=False, idempotent=False, open_world=False, surfaces=("cli",), title="Accept a proposal")
    def lesson_accept(self, proposal: str, by: str, repo: str = ".", text: str = "") -> Plain:
        """Accept ``proposal`` (an id from ``learn``) into the tracked lessons file; ``text`` replaces a rule's wording."""
        return _lesson(learn.accept(Path(repo).resolve(), proposal, by, text=text))

    @verbs.write(destructive=False, idempotent=False, open_world=False, surfaces=("cli",), title="Decline a proposal")
    def lesson_decline(self, proposal: str, by: str, repo: str = ".") -> Plain:
        """Say no to ``proposal``; the same cause is not proposed again for three months."""
        return _lesson(learn.decline(Path(repo).resolve(), proposal, by))

    @verbs.write(destructive=False, idempotent=True, open_world=False, surfaces=("cli",), title="A ticket's fix has landed")
    def lesson_fixed(self, lesson: str, repo: str = ".") -> Plain:
        """Mark a ticket lesson fixed; if its cause comes back afterwards it is proposed again."""
        return _lesson(learn.fixed(Path(repo).resolve(), lesson))

    @verbs.write(destructive=True, idempotent=True, open_world=False, surfaces=("cli",), title="Delete ended lessons")
    def lesson_prune(self, repo: str = ".") -> list[str]:
        """Delete from the lessons file every entry that ended more than three months ago; returns the ids deleted."""
        return learn.prune(Path(repo).resolve())


def _lesson(lesson: lessons.Lesson) -> Plain:
    out: Plain = {}
    out.update(asdict(lesson))
    return out
