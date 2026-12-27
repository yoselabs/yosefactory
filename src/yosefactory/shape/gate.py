"""The gate: judge the form of a shaped record. A wrong reading of the owner's intent it learns only from a second reader's review."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import TYPE_CHECKING

from yosefactory.shape.render import ticket_body
from yosefactory.shape.verdict import Finding, TicketState, Verdict

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from yosefactory.shape.record import Acceptance, Decision, Record, Ticket
    from yosefactory.shape.review import Review

__all__ = ["Finding", "TicketState", "Verdict", "judge"]

MAX_BODY_LINES = 60
MAX_WORDS = 25
_VAGUE = re.compile(
    r"\b(?:works|working|properly|correctly|as\s+expected|good|nicely|appropriate|appropriately|etc|looks\s+right)\b", re.IGNORECASE
)
_LOCAL = ("/Users/", "/home/", "~/", "C:\\")
_ALWAYS_ASK = frozenset({"money", "outside", "authority", "irreversible", "target"})


def _fold(text: str) -> str:
    return " ".join(text.split())


def _quote(rule: str, where: str, quote: str, folded: str) -> Iterator[Finding]:
    quote = _fold(quote)
    if not quote:
        yield Finding(rule, where, "empty quote")
    elif quote not in folded:
        yield Finding(rule, where, "quote is not in the source text")


def _source(record: Record, source_text: str) -> Iterator[Finding]:
    if hashlib.sha256(source_text.encode("utf-8")).hexdigest() != record.source.sha256:
        yield Finding("source", "source.sha256", "does not match the source text")
    folded = _fold(source_text)
    for intent in record.intents:
        yield from _quote("quote", intent.id, intent.quote, folded)


def _intents(record: Record) -> Iterator[Finding]:
    ticketed = {i for t in record.tickets for i in t.intents}
    for intent in record.intents:
        if intent.kind == "build" and intent.id not in ticketed and not intent.note.strip():
            yield Finding("coverage", intent.id, "build intent with no ticket and no note")
        if intent.kind in {"explain", "status"} and not intent.answer.strip():
            yield Finding("coverage", intent.id, f"{intent.kind} intent with no answer")


def _coverage(record: Record) -> Iterator[Finding]:
    kinds = {i.id: i.kind for i in record.intents}
    yield from _intents(record)
    for ticket in record.tickets:
        if not ticket.intents:
            yield Finding("coverage", ticket.key, "names no intent")
        for name in ticket.intents:
            if name not in kinds:
                yield Finding("coverage", ticket.key, f"unknown intent {name}")
            elif kinds[name] != "build":
                yield Finding("coverage", ticket.key, f"intent {name} is {kinds[name]}, not build")
    for decision in record.decisions:
        if not decision.intents:
            yield Finding("coverage", decision.id, "names no intent")
        yield from (Finding("coverage", decision.id, f"unknown intent {name}") for name in decision.intents if name not in kinds)


def _item(ticket: Ticket, item: Acceptance) -> Iterator[Finding]:
    where = f"{ticket.key}.{item.id}"
    vague = _VAGUE.search(item.then)
    if not item.then.strip():
        yield Finding("acceptance", where, "empty then")
    elif vague:
        yield Finding("acceptance", where, f"vague word in then: {vague.group(0).lower()}")
    if not item.proof.ref.strip():
        yield Finding("acceptance", where, "empty proof ref")
    if item.proof.kind == "new-test" and not item.proof.observes.strip():
        yield Finding("acceptance", where, "new-test proof without observes")
    if item.proof.kind == "owner-look" and ticket.type != "research":
        yield Finding("acceptance", where, f"owner-look proof on a {ticket.type} ticket")


def _acceptance(record: Record) -> Iterator[Finding]:
    for ticket in record.tickets:
        if not ticket.acceptance:
            yield Finding("acceptance", ticket.key, "no acceptance")
        for one, count in Counter(a.id for a in ticket.acceptance).items():
            if count > 1:
                yield Finding("acceptance", f"{ticket.key}.{one}", "duplicate acceptance id")
        for item in ticket.acceptance:
            yield from _item(ticket, item)
        if ticket.type in {"bug", "refactor"} and not any(a.keeps for a in ticket.acceptance):
            yield Finding("acceptance", ticket.key, f"{ticket.type} without an item that keeps")


def _texts(ticket: Ticket) -> Iterator[str]:
    yield from (ticket.title, ticket.outcome, ticket.area, ticket.repo, *ticket.names, *ticket.non_goals)
    for item in ticket.acceptance:
        yield from (item.given, item.when, item.then, item.proof.ref, item.proof.observes)


def _reference(record: Record) -> Iterator[Finding]:
    kinds = {d.id: d.kind for d in record.decisions}
    keys = {t.key for t in record.tickets}
    for ticket in record.tickets:
        for field, names, wrong in (("rests_on", ticket.rests_on, "ask"), ("gated_by", ticket.gated_by, "default")):
            for name in names:
                if name not in kinds:
                    yield Finding("reference", ticket.key, f"{field} names unknown decision {name}")
                elif kinds[name] == wrong:
                    yield Finding("reference", ticket.key, f"{field} names {wrong} decision {name}")
        for name in ticket.start_after:
            if name == ticket.key:
                yield Finding("reference", ticket.key, "start_after names itself")
            elif name not in keys:
                yield Finding("reference", ticket.key, f"start_after names unknown ticket {name}")
        texts = tuple(_texts(ticket))
        yield from (Finding("reference", ticket.key, f"machine-local path ({m})") for m in _LOCAL if any(m in t for t in texts))


def _loop(start: str, edges: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
    """A path from ``start`` back to itself, or nothing."""
    stack: list[tuple[str, tuple[str, ...]]] = [(start, (start,))]
    seen: set[str] = set()
    while stack:
        node, path = stack.pop()
        for nxt in edges[node]:
            if nxt == start:
                return path
            if nxt not in seen:
                seen.add(nxt)
                stack.append((nxt, (*path, nxt)))
    return ()


def _cycle(record: Record) -> Iterator[Finding]:
    keys = {t.key for t in record.tickets}
    # a ticket naming itself or an unknown ticket is a `reference` finding
    edges = {t.key: tuple(k for k in t.start_after if k in keys and k != t.key) for t in record.tickets}
    told: set[str] = set()
    for ticket in record.tickets:
        loop = () if ticket.key in told else _loop(ticket.key, edges)
        if loop:
            told.update(loop)
            yield Finding("cycle", ticket.key, f"start_after cycle: {' -> '.join((*loop, ticket.key))}")


def _size(record: Record) -> Iterator[Finding]:
    for ticket in record.tickets:
        lines = len(ticket_body(record, ticket).splitlines())
        if lines > MAX_BODY_LINES:
            yield Finding("size", ticket.key, f"body is {lines} lines, over {MAX_BODY_LINES}")
    titles = Counter(t.title for t in record.tickets)
    for ticket in record.tickets:
        if titles[ticket.title] > 1:
            yield Finding("size", ticket.key, "title repeats another ticket's")


def _decision(decision: Decision) -> Iterator[Finding]:
    ids = [o.id for o in decision.options]
    if len(ids) < 2:
        yield Finding("decision", decision.id, "fewer than 2 options")
    if len(set(ids)) < len(ids):
        yield Finding("decision", decision.id, "duplicate option ids")
    if decision.chose not in ids:
        yield Finding("decision", decision.id, f"chose {decision.chose!r} is not an option")
    if not decision.why.strip():
        yield Finding("decision", decision.id, "empty why")
    for what, text in (("says", decision.says), *((f"option {o.id}", o.label) for o in decision.options)):
        if len(text.split()) > MAX_WORDS:
            yield Finding("decision", decision.id, f"{what} is over {MAX_WORDS} words")
    yield from _stakes(decision)


def _stakes(decision: Decision) -> Iterator[Finding]:
    """A question must cost the owner less than a wrong default would."""
    low = decision.undo == "low"
    costly = decision.class_ in _ALWAYS_ASK or (decision.class_ != "none" and not low)
    if decision.kind == "default":
        if costly:
            yield Finding("decision", decision.id, f"class {decision.class_} must be asked")
        if decision.undo == "high":
            yield Finding("decision", decision.id, "undo high must be asked")
        return
    if low and not costly:
        yield Finding("decision", decision.id, "trivial question: make it a default")
    if not decision.cost.strip():
        yield Finding("decision", decision.id, "ask without cost")


def _reviewed_tickets(record: Record, review: Review) -> Iterator[Finding]:
    asks = {a.id for a in review.asks}
    keys = {t.key for t in record.tickets}
    seen = {t.key for t in review.tickets}
    yield from (Finding("intent", t.key, "review gives no verdict") for t in record.tickets if t.key not in seen)
    for ticket in review.tickets:
        if ticket.key not in keys:
            yield Finding("intent", ticket.key, "review names unknown ticket")
        elif ticket.verdict != "matches":
            yield Finding("intent", ticket.key, ticket.why)
        elif not ticket.asks:
            yield Finding("intent", ticket.key, "matches names no ask")
        else:
            yield from (Finding("intent", ticket.key, f"matches names unknown ask {a}") for a in ticket.asks if a not in asks)


def _review(record: Record, review: Review, source_text: str, record_sha256: str) -> Iterator[Finding]:
    if review.intake != record.intake:
        yield Finding("intent", "review.intake", f"review is of intake {review.intake}")
    if record_sha256 and review.record_sha256 != record_sha256:
        yield Finding("intent", "review.record_sha256", "review is of another revision")
    folded = _fold(source_text)
    for ask in review.asks:
        yield from _quote("intent", ask.id, ask.quote, folded)
    yield from _reviewed_tickets(record, review)
    yield from (Finding("intent", m.ask, m.why) for m in review.missed)
    yield from (Finding("intent", d.id, f"{d.verdict}: {d.why}") for d in review.decisions if d.verdict != "fine")


def judge(
    record: Record,
    source_text: str,
    answers: Mapping[str, str] | None = None,
    *,
    max_questions: int = 3,
    review: Review | None = None,
    record_sha256: str = "",
) -> Verdict:
    """Every finding against the record's form, each ticket ready or held, and which questions reach the owner.

    An answer counts when it names an option of its decision; an answer for a decision the record lacks is ignored.
    ``review`` adds the second reader's objections as ``intent`` findings; ``record_sha256`` is the digest of the record it must be of.
    """
    gating = Counter(d for t in record.tickets for d in set(t.gated_by))
    findings = [*_source(record, source_text), *_coverage(record), *_acceptance(record), *_reference(record)]
    findings += [*_cycle(record), *_size(record)]
    answered: set[str] = set()
    for decision in record.decisions:
        findings += _decision(decision)
        answer = (answers or {}).get(decision.id)
        if answer is not None and answer in {o.id for o in decision.options}:
            answered.add(decision.id)
        elif answer is not None:
            findings.append(Finding("decision", decision.id, f"answer {answer!r} is not an option"))
    if review is not None:
        findings += _review(record, review, source_text, record_sha256)
    states = [(t.key, tuple(d for d in t.gated_by if d not in answered)) for t in record.tickets]
    order = {d.id: i for i, d in enumerate(record.decisions)}
    waiting = sorted((d.id for d in record.decisions if d.kind == "ask" and d.id not in answered), key=lambda d: (-gating[d], order[d]))
    cut = max(max_questions, 0)
    return Verdict(
        findings=tuple(findings),
        tickets=tuple(TicketState(key, "held" if waits else "ready", waits) for key, waits in states),
        asked=tuple(waiting[:cut]),
        parked=tuple(waiting[cut:]),
        reviewed=review is not None,
    )
