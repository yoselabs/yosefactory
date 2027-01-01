from __future__ import annotations

import os
import secrets
import time
from pathlib import Path
from typing import TYPE_CHECKING

import verbs
from any_slot import SlotError

from yosefactory.feature import spec as specs
from yosefactory.feature.cap import Capped, CapReachedError, spent
from yosefactory.feature.controller import BusyError, observe, settle, split_only
from yosefactory.feature.derive import derive
from yosefactory.feature.jsonx import parse_object
from yosefactory.feature.real import DEFAULT_CAP_USD, build_world, reviewer_for, settings_for
from yosefactory.feature.record import Feature, Record, records_dir
from yosefactory.feature.review.brief import brief, file_changes
from yosefactory.feature.review.serve import FeatureSource
from yosefactory.feature.reviewer import review_once
from yosefactory.feature.shaping import steps
from yosefactory.feature.shaping.agent_ask import ClaudeAsk

if TYPE_CHECKING:
    from yosefactory.feature.model import Spec

__all__ = ["ALIASES", "FeatureVerbs"]

type Plain = dict[str, object]

ALIASES = {
    "feature_new": ("feature", "new"),
    "feature_say": ("feature", "say"),
    "feature_spec": ("feature", "spec"),
    "feature_draft": ("feature", "draft"),
    "feature_plan": ("feature", "plan"),
    "feature_advance": ("feature", "advance"),
    "feature_next": ("feature", "next"),
    "feature_answer": ("feature", "answer"),
    "feature_go": ("feature", "go"),
    "feature_show": ("feature", "show"),
    "feature_review": ("feature", "review"),
    "feature_brief": ("feature", "brief"),
}


def _asker(repo: str, record: Record) -> Capped:
    root = Path(repo).resolve()
    meter = ClaudeAsk(root)
    return Capped(meter, meter, record, float(settings_for(root).number("cap_usd", DEFAULT_CAP_USD)))


def _readable(feature: str, spec: Spec | None, stamp: Feature) -> str:
    if spec is None:
        return f"{feature}: no spec yet"
    lines = [f"{feature}: {spec.title} (revision {spec.revision}, {'go said' if stamp.spec_revision else 'not yet go'})", "Points:"]
    lines += [f"  {p.id} [{p.proof}] {p.text}" for p in spec.points]
    lines += ["Decisions:", *(f"  {d.id} [{d.mode}{', ' + d.value if d.value else ''}] {d.text}" for d in spec.decisions)]
    return "\n".join(lines)


def _record(repo: str, feature: str) -> Record:
    return Record(records_dir(os.environ), Path(repo).resolve().name, feature)


def _source(repo: str) -> FeatureSource:
    root = Path(repo).resolve()
    return FeatureSource(records_dir(os.environ), root, lambda record: build_world(root, record, os.environ))


def _questions(record: Record) -> list[Plain]:
    return [{"id": q.id, "text": q.text, "options": list(q.options), "cost": q.cost} for q in steps.next_questions(record)]


class FeatureVerbs:
    @verbs.write(destructive=False, idempotent=False, open_world=False, title="Start a feature record for an idea")
    def feature_new(self, repo: str = ".") -> Plain:
        """Make an empty feature record for ``repo`` in the private records folder; returns its id."""
        identifier = f"F-{time.strftime('%Y%m%d', time.gmtime())}-{secrets.token_hex(2)}"
        record = _record(repo, identifier)
        record.dir.mkdir(parents=True, exist_ok=True)
        return {"feature": identifier, "dir": str(record.dir)}

    @verbs.write(destructive=False, idempotent=False, open_world=False, title="Store the owner's words verbatim")
    def feature_say(self, feature: str, words: str, by: str, repo: str = ".") -> Plain:
        """Append ``words`` unchanged to the feature's source; ``by`` is whose words they are, owner or coordinator, never guessed."""
        return {"digest": _record(repo, feature).say(words, by=by)}

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Submit a proposed spec to the gate")
    def feature_spec(self, feature: str, spec_json: str, repo: str = ".") -> Plain:
        """Check the spec an agent proposes against the stored words; it is kept only when the gate finds nothing."""
        record = _record(repo, feature)
        before = record.spec()
        try:
            spec = specs.parse(parse_object(spec_json), (before.revision if before else 0) + 1)
        except (specs.SpecError, ValueError) as exc:
            return {"kept": False, "problems": [str(exc)]}
        problems = specs.gate(spec, record.sources())
        if not problems:
            record.write_spec(spec)
        return {"kept": not problems, "problems": problems, "revision": spec.revision}

    @verbs.write(destructive=False, idempotent=False, open_world=True, title="Let an agent draft and grill the spec")
    def feature_draft(self, feature: str, repo: str = ".", *, enough: bool = False) -> Plain:
        """Draft the spec from the stored words with an agent, then grill it with a fresh one; ``enough`` defaults cheap open items."""
        record = _record(repo, feature)
        ask = _asker(repo, record)
        try:
            problems = steps.propose_spec(ask, record)[1]
            if problems:
                return {"ready": False, "open": problems, "spent_usd": spent(record)}
            result = steps.grill(ask, record, enough=enough)
        except CapReachedError as exc:
            return {"ready": False, "open": [str(exc)], "spent_usd": spent(record)}
        return {"ready": result.ready, "open": list(result.open), "revision": result.spec.revision, "spent_usd": spent(record)}

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Split the feature into subtasks and show them, run nothing")
    def feature_plan(self, feature: str, repo: str = ".") -> Plain:
        """Split a spec the owner said go to into subtasks with their dependencies and keep the split; no task is filed or started."""
        record = _record(repo, feature)
        ask = _asker(repo, record)
        try:
            tasks, problems, warnings = split_only(record, ask, settings_for(Path(repo).resolve()).number("slots", 2))
        except CapReachedError as exc:
            return {"tasks": [], "problems": [str(exc)], "warnings": [], "spent_usd": spent(record)}
        rows = [
            {"key": t.key, "title": t.title, "size": t.size, "serves": list(t.serves), "touches": list(t.touches), "needs": list(t.needs)}
            for t in tasks
        ]
        return {"tasks": rows, "problems": problems, "warnings": list(warnings), "spent_usd": spent(record)}

    @verbs.write(
        destructive=False, idempotent=False, open_world=True, title="Review a feature's whole change once, whatever its setting says"
    )
    def feature_review(self, feature: str, repo: str = ".", *, again: bool = False) -> Plain:
        """Ask one read-only review of the feature's tip; writes only the review note. A tip already reviewed needs ``again``."""
        root = Path(repo).resolve()
        record = _record(repo, feature)
        world = build_world(root, record)
        inputs = observe(world)
        reviewer = reviewer_for(root, dict(os.environ), settings_for(root), lambda work: work())
        return review_once(reviewer, record, inputs.feature, derive(inputs).tip, again=again)

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Move a feature forward as far as it can go now")
    def feature_advance(self, feature: str, repo: str = ".") -> Plain:
        """Split, run ready tasks in slots, merge them into the feature branch and prove it; safe to run again after a kill."""
        root = Path(repo).resolve()
        record = _record(repo, feature)
        try:
            report = settle(build_world(root, record))
        except CapReachedError as exc:
            return {"state": "stopped", "did": [], "needs_you": [str(exc)], "cost_usd": 0.0, "warnings": []}
        except BusyError as exc:
            return {"state": "busy", "did": [], "needs_you": [], "cost_usd": 0.0, "warnings": [str(exc)]}
        except SlotError as exc:
            return {"state": "stopped", "did": [], "needs_you": [f"slots: {exc}"], "cost_usd": 0.0, "warnings": []}
        view = report.view
        return {
            "state": view.state if view else "unknown",
            "did": list(report.did),
            "needs_you": list(view.needs_you) if view else [],
            "cost_usd": view.cost_usd if view else 0.0,
            "warnings": list(report.warnings),
        }

    @verbs.read(open_world=False, title="The questions still open, at most three")
    def feature_next(self, feature: str, repo: str = ".") -> Plain:
        """Return the costliest open questions with their options; ask exactly these and nothing else."""
        return {"questions": _questions(_record(repo, feature))}

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Record the owner's answer to a question")
    def feature_answer(self, feature: str, question: str, value: str, by: str, repo: str = ".") -> Plain:
        """Write the answer to a spec decision or an owner question; ``value`` is the owner's choice."""
        record = _record(repo, feature)
        if not steps.answer(record, question, value, by=by):
            return {"questions": _questions(record), "error": f"no open question or decision {question}"}
        return {"questions": _questions(record)}

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Say go: freeze the spec revision and budget")
    def feature_go(self, feature: str, by: str, base: str = "main", estimate_usd: float = 0.0, repo: str = ".") -> Plain:
        """Refused with the reasons while the gate or an open question objects; otherwise stamps the revision and the estimate."""
        problems = steps.go(_record(repo, feature), base, estimate_usd, by=by)
        return {"gone": not problems, "problems": problems}

    @verbs.read(open_world=False, title="A feature's spec, questions and stamps")
    def feature_show(self, feature: str, repo: str = ".") -> Plain:
        """Return the record's own view: title, points, open questions and whether the owner said go; tasks live in the tracker."""
        record = _record(repo, feature)
        spec = record.spec()
        stamp = record.feature_json()
        return {
            "feature": feature,
            "title": spec.title if spec else "",
            "revision": spec.revision if spec else 0,
            "points": [
                {"id": p.id, "text": p.text, "plain": p.plain, "decisions": list(p.decisions), "proof": p.proof}
                for p in (spec.points if spec else ())
            ],
            "decisions": [{"id": d.id, "text": d.text} for d in (spec.decisions if spec else ())],
            "questions": _questions(record),
            "go": stamp.spec_revision > 0,
            "planned": bool(stamp.planned),
            "text": _readable(feature, spec, stamp),
            "said_by": [{"what": what, "by": by} for what, by in record.provenance()],
        }

    @verbs.read(open_world=False, title="A feature's review for a conversation: promises, proof, changes, cost, pictures as files")
    def feature_brief(self, feature: str, repo: str = ".", file: str = "") -> Plain:
        """Return what the review page shows, sized for a conversation; ``file`` returns that file's changes instead.

        It only reads. Accepting, waiving and confirming a look stay the owner's acts on the page.
        """
        source = _source(repo)
        view = source.one(feature)
        if view is None:
            return {"feature": feature, "found": False, "text": f"{feature}: no such feature in this repository"}
        return file_changes(view, file) if file else brief(view, source.files(feature))
