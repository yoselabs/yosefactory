from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from yosefactory.serve.intents import Inbox
from yosefactory.serve.sources import read_from, text

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.loop.state import Store, Work

__all__ = ["Asked", "asked", "carried_into", "instructions", "launch_text", "restart", "source", "unanswered"]

_NOTE = "carried into the restarted run"
_OWNER_RECHECK_S = 300.0


@dataclass(frozen=True, slots=True)
class Asked:
    question: str
    prompt: str
    answer: str | None


def asked(repo: Path, run: str) -> list[Asked]:
    _, lines = read_from(repo / ".yose" / "events" / f"{run}.jsonl", 0)
    prompts = {text(line, "id"): text(line, "text") for line in lines if line.get("type") == "question"}
    given = {i.question: i.value or i.kind for i in Inbox(repo).all(run) if i.kind in {"answer", "approve"} and i.question in prompts}
    return [Asked(qid, prompt, given.get(qid)) for qid, prompt in prompts.items()]


def unanswered(repo: Path, run: str) -> bool:
    return any(a.answer is None for a in asked(repo, run))


def instructions(repo: Path, run: str) -> str:
    rows = asked(repo, run)
    if not rows:
        return ""
    lines = [f"- The owner was asked: {a.prompt}\n  The owner answered: {a.answer}" for a in rows if a.answer is not None]
    return "\n\n## Questions the owner already answered in an earlier run of this ticket\n" + "\n".join(lines) if lines else ""


def carried_into(repo: Path, run: str, new_run: str) -> None:
    inbox = Inbox(repo)
    for intent in inbox.pending(run):
        if intent.kind in {"answer", "approve"}:
            inbox.confirm(intent, note=f"{_NOTE} {new_run}")


def source(store: Store, work: Work) -> str:
    return store.meta(f"carry/{work.run_id}") or work.run_id


def restart(store: Store, repo: Path, work: Work, version: str, now: float) -> Work | None:
    key = f"restarted/{work.ticket}/{version}"
    if not version or store.meta(key):
        return None
    store.set_meta(key, work.run_id)
    again = replace(work, state="queued", attempt=work.attempt + 1, launches=0, crashes=0, since=now, wake_at=None, wait="")
    store.set_meta(f"carry/{again.run_id}", source(store, work))
    note = f"the workflow changed while run {work.run_id} was paused; started again as a new attempt on the new version"
    if unanswered(repo, source(store, work)):
        return replace(again, wait="owner", wake_at=now + _OWNER_RECHECK_S, note=f"{note}; waiting for the owner's answer")
    return replace(again, note=note)


def launch_text(store: Store, repo: Path, work: Work, task: str) -> tuple[str, bool]:
    origin = store.meta(f"carry/{work.run_id}")
    if not origin:
        return task, True
    if unanswered(repo, origin):
        return task, False
    carried_into(repo, origin, work.run_id)
    return task + instructions(repo, origin), True
