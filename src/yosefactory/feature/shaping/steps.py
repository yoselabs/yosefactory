from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from yosefactory.feature import spec as specs
from yosefactory.feature.jsonx import JsonError, flag, items, parse_object, strs, text
from yosefactory.feature.model import Spec, TaskPlan
from yosefactory.feature.record import Question
from yosefactory.feature.shaping import plan as plans

if TYPE_CHECKING:
    from collections.abc import Sequence

    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.ports import Ask
    from yosefactory.feature.record import Record

__all__ = [
    "GrillResult",
    "Limits",
    "Split",
    "apply_patch",
    "go",
    "grill",
    "limits_for",
    "next_questions",
    "parse_json",
    "propose_spec",
    "split",
]

_REPAIRS = 2
_SMALL_WORDS = 120
_MEDIUM_WORDS = 400
_FENCE = re.compile(r"\{.*\}", re.DOTALL)
_MAX_QUESTIONS = 3


@dataclass(frozen=True, slots=True)
class Limits:
    rounds: int
    points: int


def limits_for(sources: Sequence[str]) -> Limits:
    words = sum(len(s.split()) for s in sources)
    if words <= _SMALL_WORDS:
        return Limits(1, 5)
    return Limits(2, 8) if words <= _MEDIUM_WORDS else Limits(3, 14)


def parse_json(raw: str) -> Obj:
    found = _FENCE.search(raw)
    if not found:
        message = "no JSON object in the answer"
        raise specs.SpecError(message)
    try:
        return parse_object(found.group(0))
    except JsonError as exc:
        raise specs.SpecError(str(exc)) from exc


def _spec_prompt(sources: Sequence[str], previous: str, problems: Sequence[str], limit: int) -> str:
    words = "\n---\n".join(sources)
    fix = "\nFix these first:\n- " + "\n- ".join(problems) if problems else ""
    return (
        "Turn the owner's words into a spec. Answer with one JSON object: title, intents [{id, quote}] (quote = exact words "
        "from below), decisions [{id, text, cost cheap|costly, mode asked|defaulted, value, default}], points [{id, text, proof "
        "test|command|screenshot|look, command [], before false|true, plain, decisions []}] "
        "(one proof each; a test or command names its argv; "
        "set before true on a screenshot point that shows a change to something that already exists, so a picture before the "
        "change is taken beside the one after), non_goals [].\n"
        "Every point has plain: one sentence for the owner saying what he will notice, in everyday words, with no code names, file "
        "names, ids or decision numbers; text stays the exact wording that is checked and proven, plain must say the same thing. "
        "A point lists in decisions the ids of the decisions it depends on; each decision text is one short line.\n"
        "A costly decision is never defaulted. Write point text and title in plain cleaned wording, never copying the owner's sentences.\n"
        f"Use the fewest points that prove the idea, at most {limit}; put edge cases inside the point they belong to. "
        "A rare edge case with an easy default is a cheap decision with a default, not a question. "
        "If the work needs changes in another repository, add a costly decision whose text lists the options "
        "(split into one feature per repository, do only this repository, or something else).\n"
        f"Owner's words:\n{words}\nCurrent spec:\n{previous or 'none'}{fix}"
    )


def propose_spec(ask: Ask, record: Record) -> tuple[Spec, list[str]]:
    sources = record.sources()
    current = record.spec()
    previous = specs.dump(current) if current else ""
    limit = limits_for(sources).points
    problems: list[str] = []
    spec = current or Spec(0, "", (), (), ())
    for _ in range(_REPAIRS + 1):
        try:
            spec = replace(
                specs.parse(
                    parse_json(ask("shape", _spec_prompt(sources, previous, problems, limit))), (current.revision if current else 0) + 1
                ),
                version=specs.PLAIN_VERSION,
            )
        except specs.SpecError as exc:
            problems = [str(exc)]
            continue
        problems = [*specs.gate(spec, sources), *_too_many(spec, limit)]
        if not problems:
            break
    if not problems:
        spec = _default_open(spec)
        record.write_spec(spec)
    return spec, problems


def _too_many(spec: Spec, limit: int) -> list[str]:
    if len(spec.points) <= limit:
        return []
    return [f"{len(spec.points)} points; at most {limit}: merge edge cases into the point they belong to"]


@dataclass(frozen=True, slots=True)
class GrillResult:
    spec: Spec
    ready: bool
    open: tuple[str, ...]


def _grill_prompt(sources: Sequence[str], spec: Spec, *, questions: bool) -> str:
    ask = (
        "questions [{id, text, options [], cost cheap|costly}]: list every question you need answered, all now, only those whose "
        "wrong answer is costly or changes what is built; a rare edge case with an easy default is not a question. "
        if questions
        else "Ask no questions. "
    )
    return (
        "You see only the owner's words and the spec. Attack the spec, and also say what can be cut. Answer one JSON object: "
        "objections [{text, sure true|false, changes build|proof}] (an objection counts only if it changes what gets built "
        "or how it is proven; when a point's plain sentence does not say the same as its text, that is a sure objection that "
        f"changes proof), cuts [point ids that are not needed to prove the idea], {ask}\n"
        f"Owner's words:\n{chr(10).join(sources)}\nSpec:\n{specs.dump(spec)}"
    )


def _objections(raw: Obj) -> tuple[list[str], list[Question], list[str]]:
    try:
        sure = [
            text(o, "text")
            for o in items(raw.get("objections", []), "objections")
            if flag(o, "sure") and text(o, "changes") in {"build", "proof"}
        ]
        asked = [
            Question(text(q, "id"), text(q, "text"), strs(q, "options"), text(q, "cost", "cheap"))
            for q in items(raw.get("questions", []), "questions")
            if q.get("id")
        ]
        cuts = list(strs(raw, "cuts"))
    except JsonError as exc:
        raise specs.SpecError(str(exc)) from exc
    return sure, asked, cuts


def _cut(spec: Spec, ids: Sequence[str]) -> Spec:
    kept = tuple(p for p in spec.points if p.id not in ids)
    return replace(spec, points=kept) if kept and len(kept) < len(spec.points) else spec


def _default_open(spec: Spec) -> Spec:
    decisions = tuple(
        replace(d, mode="defaulted", value=d.default) if d.mode == "asked" and not d.value and d.cost == "cheap" and d.default else d
        for d in spec.decisions
    )
    return replace(spec, decisions=decisions)


def grill(ask: Ask, record: Record, *, enough: bool = False, rounds: int | None = None) -> GrillResult:
    spec = record.spec()
    if spec is None:
        message = "there is no spec to grill"
        raise specs.SpecError(message)
    sources = record.sources()
    sure: list[str] = []
    for n in range(limits_for(sources).rounds if rounds is None else rounds):
        sure, asked, cuts = _objections(parse_json(ask("review", _grill_prompt(sources, spec, questions=n == 0))))
        decided = {d.id for d in spec.decisions}
        for question in asked:
            if question.cost == "costly" and question.id not in decided:
                record.ask(question)
        cut = _cut(spec, cuts)
        if cut is not spec:
            spec = cut
            record.write_spec(spec)
        if not sure:
            break
        spec, problems = propose_spec_from(ask, record, spec, sure)
        if problems:
            sure = problems
    if enough:
        spec = _default_open(spec)
        record.write_spec(replace(spec, revision=spec.revision))
    open_items = (
        *sure,
        *specs.gate(spec, sources),
        *specs.unanswered(spec),
        *(f"question:{q.id}" for q in record.questions() if not q.answer),
    )
    return GrillResult(spec, not open_items, tuple(open_items))


def _patch_prompt(sources: Sequence[str], spec: Spec, notes: Sequence[str]) -> str:
    return (
        "Change only the parts of the spec these notes affect. Answer one JSON object with only what changes: "
        "points [full point objects with their plain sentence, new or replaced, same ids replace], decisions [same, by id], "
        "remove [ids of points or decisions "
        "to drop]. Leave everything else out.\n"
        "Notes:\n- " + "\n- ".join(notes) + f"\nOwner's words:\n{chr(10).join(sources)}\nSpec:\n{specs.dump(spec)}"
    )


def apply_patch(spec: Spec, patch: Obj) -> Spec:
    base = parse_object(specs.dump(spec))
    gone = set(strs(patch, "remove"))
    for key in ("points", "decisions"):
        changed = {text(r, "id"): r for r in items(patch.get(key, []), key)}
        rows = [changed.pop(text(r, "id"), r) for r in items(base.get(key, []), key) if text(r, "id") not in gone]
        base[key] = [*rows, *changed.values()]
    return specs.parse(base, spec.revision)


def propose_spec_from(ask: Ask, record: Record, spec: Spec, objections: Sequence[str]) -> tuple[Spec, list[str]]:
    sources = record.sources()
    limit = limits_for(sources).points
    problems: list[str] = []
    for _ in range(_REPAIRS + 1):
        try:
            revised = apply_patch(spec, parse_json(ask("shape", _patch_prompt(sources, spec, [*objections, *problems]))))
        except specs.SpecError as exc:
            problems = [str(exc)]
            continue
        problems = [*specs.gate(revised, sources), *_too_many(revised, limit)]
        if not problems:
            record.write_spec(revised)
            return revised, []
    return spec, problems


def next_questions(record: Record) -> list[Question]:
    spec = record.spec()
    asked = [Question(d.id, d.text, (), d.cost) for d in (spec.decisions if spec else ()) if d.mode == "asked" and not d.value.strip()]
    rows = [*asked, *(q for q in record.questions() if not q.answer)]
    rows.sort(key=lambda q: q.cost != "costly")
    return rows[:_MAX_QUESTIONS]


def answer(record: Record, question: str, value: str, *, by: str) -> bool:
    spec = record.spec()
    decision = spec is not None and any(d.id == question for d in spec.decisions)
    known = any(q.id == question for q in record.questions())
    if not decision and not known:
        return False
    if spec is not None and decision:
        record.write_spec(replace(spec, decisions=tuple(replace(d, value=value) if d.id == question else d for d in spec.decisions)))
    if known:
        record.answer(question, value, by=by)
    else:
        record.note(f"answer/{question}", by)
    return True


def _open_line(record: Record, q: Question) -> str:
    answer = f'yose feature answer --feature {record.feature} --question {q.id} --value "<answer>" --by <owner|coordinator>'
    return f"question:{q.id} is open: {q.text} (answer with: {answer})"


def go(record: Record, base: str, estimate_usd: float, *, by: str) -> list[str]:
    spec = record.spec()
    if spec is None:
        return ["there is no spec"]
    problems = [
        *specs.gate(spec, record.sources()),
        *specs.unanswered(spec),
        *(_open_line(record, q) for q in record.questions() if not q.answer),
    ]
    if problems:
        return problems
    record.note(f"go/{spec.revision}", by)
    feature = record.feature_json()
    record.write_feature(replace(feature, title=spec.title, base=base, spec_revision=spec.revision, estimate_usd=estimate_usd))
    return []


@dataclass(frozen=True, slots=True)
class Split:
    tasks: tuple[TaskPlan, ...]
    problems: tuple[str, ...]
    warnings: tuple[str, ...] = ()
    chain: int = 0


def _plan_prompt(spec: Spec, problems: Sequence[str], slots: int) -> str:
    published = {
        "title": spec.title,
        "points": [{"id": p.id, "text": p.text, "proof": p.proof} for p in spec.points],
        "decisions": [{"id": d.id, "text": d.text, "value": d.value} for d in spec.decisions],
        "non_goals": list(spec.non_goals),
    }
    fix = "\nFix these first:\n- " + "\n- ".join(problems) if problems else ""
    return (
        "Split this spec into technical tasks. Answer one JSON object: tasks [{key T1.., title, size s|m, serves [point ids], "
        "touches [paths you expect to edit], needs [task keys], brief}]. Every point is served by a task; no task is larger than m; "
        "a task defining names others use comes first; brief is a self-contained instruction in plain words. "
        f"{slots} tasks can run at once: cut along files so tasks that can run together touch different files, and when the work is "
        "one chain of dependent edits make it one task. Documentation goes into the task that makes the change, never its own task. "
        f"Do not list the proof commands; they are added.\n{json.dumps(published)}{fix}"
    )


def size_of(value: str) -> Literal["s", "m", "l"]:
    return "s" if value == "s" else "m" if value == "m" else "l"


def _tasks(raw: Obj) -> tuple[TaskPlan, ...]:
    try:
        return tuple(
            TaskPlan(
                text(r, "key"),
                text(r, "title"),
                size_of(text(r, "size")),
                strs(r, "serves"),
                strs(r, "touches"),
                strs(r, "needs"),
                text(r, "brief"),
            )
            for r in items(raw.get("tasks"), "tasks")
        )
    except JsonError as exc:
        raise specs.SpecError(str(exc)) from exc


def _with_proofs(spec: Spec, tasks: Sequence[TaskPlan]) -> tuple[TaskPlan, ...]:
    points = {p.id: p for p in spec.points}
    out: list[TaskPlan] = []
    for task in tasks:
        proofs = [f"{points[i].id}: {' '.join(points[i].command)}" for i in task.serves if i in points and points[i].command]
        extra = "\n\nProve it with:\n" + "\n".join(proofs) if proofs else ""
        out.append(replace(task, brief=task.brief + extra))
    return tuple(out)


def split(ask: Ask, spec: Spec, slots: int = 2) -> Split:
    ids = {p.id for p in spec.points}
    problems: list[str] = []
    tasks: tuple[TaskPlan, ...] = ()
    for _ in range(_REPAIRS + 1):
        try:
            tasks = tuple(plans.with_overlap_needs(_tasks(parse_json(ask("plan", _plan_prompt(spec, problems, slots))))))
        except specs.SpecError as exc:
            problems = [str(exc)]
            continue
        problems = plans.check_plan(ids, tasks)
        if not problems:
            merged = plans.straight_line_as_one(tasks)
            note = ("the tasks form one chain, so they run as one task",) if len(merged) < len(tasks) else ()
            chain = plans.longest_chain(merged)
            shape = f"longest chain {chain} of {len(merged)} tasks, {slots} slots"
            return Split(_with_proofs(spec, merged), (), (*note, shape), chain)
    return Split(tasks, tuple(problems))
