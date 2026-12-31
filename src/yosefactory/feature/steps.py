from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from yosefactory.feature import plan as plans
from yosefactory.feature import spec as specs
from yosefactory.feature.jsonx import JsonError, flag, items, parse_object, strs, text
from yosefactory.feature.model import Spec, TaskPlan
from yosefactory.feature.record import Question

if TYPE_CHECKING:
    from collections.abc import Sequence

    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.ports import Ask
    from yosefactory.feature.record import Record

__all__ = ["GrillResult", "Split", "go", "grill", "next_questions", "parse_json", "propose_spec", "split"]

_REPAIRS = 2
_GRILL_ROUNDS = 3
_FENCE = re.compile(r"\{.*\}", re.DOTALL)
_MAX_QUESTIONS = 3


def parse_json(raw: str) -> Obj:
    found = _FENCE.search(raw)
    if not found:
        message = "no JSON object in the answer"
        raise specs.SpecError(message)
    try:
        return parse_object(found.group(0))
    except JsonError as exc:
        raise specs.SpecError(str(exc)) from exc


def _spec_prompt(sources: Sequence[str], previous: str, problems: Sequence[str]) -> str:
    words = "\n---\n".join(sources)
    fix = "\nFix these first:\n- " + "\n- ".join(problems) if problems else ""
    return (
        "Turn the owner's words into a spec. Answer with one JSON object: title, intents [{id, quote}] (quote = exact words "
        "from below), decisions [{id, text, cost cheap|costly, mode asked|defaulted, value, default}], points [{id, text, proof "
        "test|command|screenshot|look, command []}] (one proof each; a test or command names its argv), non_goals [].\n"
        "A costly decision is never defaulted. Write point text and title in plain cleaned wording, never copying the owner's sentences.\n"
        f"Owner's words:\n{words}\nCurrent spec:\n{previous or 'none'}{fix}"
    )


def propose_spec(ask: Ask, record: Record) -> tuple[Spec, list[str]]:
    sources = record.sources()
    current = record.spec()
    previous = specs.dump(current) if current else ""
    problems: list[str] = []
    spec = current or Spec(0, "", (), (), ())
    for _ in range(_REPAIRS + 1):
        try:
            spec = specs.parse(
                parse_json(ask("shape", _spec_prompt(sources, previous, problems))), (current.revision if current else 0) + 1
            )
        except specs.SpecError as exc:
            problems = [str(exc)]
            continue
        problems = specs.gate(spec, sources)
        if not problems:
            break
    record.write_spec(spec) if not problems else None
    return spec, problems


@dataclass(frozen=True, slots=True)
class GrillResult:
    spec: Spec
    ready: bool
    open: tuple[str, ...]


def _grill_prompt(sources: Sequence[str], spec: Spec) -> str:
    return (
        "You see only the owner's words and the spec. Attack the spec. Answer one JSON object: objections [{text, sure true|false}], "
        "questions [{id, text, options [], cost cheap|costly}] "
        "(only questions whose wrong answer is costly or that change what is built).\n"
        f"Owner's words:\n{chr(10).join(sources)}\nSpec:\n{specs.dump(spec)}"
    )


def _objections(raw: Obj) -> tuple[list[str], list[Question]]:
    try:
        sure = [text(o, "text") for o in items(raw.get("objections", []), "objections") if flag(o, "sure")]
        asked = [
            Question(text(q, "id"), text(q, "text"), strs(q, "options"), text(q, "cost", "cheap"))
            for q in items(raw.get("questions", []), "questions")
            if q.get("id")
        ]
    except JsonError as exc:
        raise specs.SpecError(str(exc)) from exc
    return sure, asked


def _default_open(spec: Spec) -> Spec:
    decisions = tuple(
        replace(d, mode="defaulted", value=d.default) if d.mode == "asked" and not d.value and d.cost == "cheap" and d.default else d
        for d in spec.decisions
    )
    return replace(spec, decisions=decisions)


def grill(ask: Ask, record: Record, *, enough: bool = False, rounds: int = _GRILL_ROUNDS) -> GrillResult:
    spec = record.spec()
    if spec is None:
        message = "there is no spec to grill"
        raise specs.SpecError(message)
    sources = record.sources()
    sure: list[str] = []
    for _ in range(rounds):
        sure, asked = _objections(parse_json(ask("review", _grill_prompt(sources, spec))))
        decided = {d.id for d in spec.decisions}
        for question in asked:
            if question.cost == "costly" and question.id not in decided:
                record.ask(question)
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


def propose_spec_from(ask: Ask, record: Record, spec: Spec, objections: Sequence[str]) -> tuple[Spec, list[str]]:
    sources = record.sources()
    problems: list[str] = []
    for _ in range(_REPAIRS + 1):
        try:
            revised = specs.parse(
                parse_json(ask("shape", _spec_prompt(sources, specs.dump(spec), [*objections, *problems]))), spec.revision
            )
        except specs.SpecError as exc:
            problems = [str(exc)]
            continue
        problems = specs.gate(revised, sources)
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


def _plan_prompt(spec: Spec, problems: Sequence[str]) -> str:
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
        f"a task defining names others use comes first; brief is a self-contained instruction in plain words.\n{json.dumps(published)}{fix}"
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


def split(ask: Ask, spec: Spec) -> Split:
    ids = {p.id for p in spec.points}
    problems: list[str] = []
    tasks: tuple[TaskPlan, ...] = ()
    for _ in range(_REPAIRS + 1):
        try:
            tasks = tuple(plans.with_overlap_needs(_tasks(parse_json(ask("plan", _plan_prompt(spec, problems))))))
        except specs.SpecError as exc:
            problems = [str(exc)]
            continue
        problems = plans.check_plan(ids, tasks)
        warnings = tuple(f"{t.key}: serves more than {plans.MAX_SERVES} points" for t in tasks if len(t.serves) > plans.MAX_SERVES)
        if not problems:
            return Split(tasks, (), warnings)
    return Split(tasks, tuple(problems))
