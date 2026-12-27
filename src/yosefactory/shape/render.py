"""What a worker reads (the ticket body) and what the owner reads (the digest)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from yosefactory.shape.record import Acceptance, Decision, Record, Ticket
    from yosefactory.shape.verdict import Verdict

__all__ = ["digest", "ticket_body"]

_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _chosen(decision: Decision) -> str:
    return next((o.label for o in decision.options if o.id == decision.chose), decision.chose)


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _criterion(item: Acceptance) -> str:
    clauses = [f"{word} {text.strip()}" for word, text in (("given", item.given), ("when", item.when), ("then", item.then)) if text.strip()]
    said = ", ".join(clauses)
    line = f"- [ ] {item.id}: {_sentence(said[:1].upper() + said[1:])} Proof: {item.proof.kind} {item.proof.ref}".rstrip()
    if item.proof.observes:
        line += f" (observes {item.proof.observes})"
    return line + (" Must stay the same." if item.keeps else "")


def _decision_lines(record: Record, ticket: Ticket) -> list[str]:
    by_id = {d.id: d for d in record.decisions}
    lines = [f"- {d} (default, open to veto): {by_id[d].says} -> {_chosen(by_id[d])}" for d in ticket.rests_on if d in by_id]
    return lines + [f"- {d} (waits for the owner): {by_id[d].says}" for d in ticket.gated_by if d in by_id]


def ticket_body(record: Record, ticket: Ticket) -> str:
    """The contract a worker gets: outcome, acceptance, what is out, the decisions it stands on, what it waits for."""
    titles = {t.key: t.title for t in record.tickets}
    build = [ticket.outcome]
    if ticket.repo:
        build.append(f"Repository: {ticket.repo}")
    if ticket.area:
        build.append(f"Area: {ticket.area}")
    if ticket.names:
        build.append(f"Names: {', '.join(ticket.names)}")
    sections = [
        ("What to build", "\n\n".join(build)),
        ("Acceptance criteria", "\n".join(_criterion(a) for a in ticket.acceptance)),
        ("Out of scope", "\n".join(f"- {g}" for g in ticket.non_goals)),
        ("Decisions", "\n".join(_decision_lines(record, ticket))),
        ("Blocked by", "\n".join(f"- {titles.get(k, k)}" for k in ticket.start_after)),
    ]
    return "\n\n".join(f"## {name}\n\n{text}" for name, text in sections[:2] + [s for s in sections[2:] if s[1]]) + "\n"


def _heard(record: Record) -> list[str]:
    ticketed = {i for t in record.tickets for i in t.intents}
    lines = ["Heard:"]
    for intent in record.intents:
        line = f"{intent.id} {intent.kind}: {intent.says}"
        if intent.note and (intent.kind != "build" or intent.id not in ticketed):
            line += f" ({intent.note})"
        lines.append(line)
        if intent.answer:
            lines.append(f"   Answer: {intent.answer}")
    return lines


def _tickets(record: Record, verdict: Verdict) -> list[str]:
    waits = {s.key: s.waits_on for s in verdict.tickets}
    lines: list[str] = []
    for ticket in record.tickets:
        held = waits.get(ticket.key, ())
        state = f"waits on {', '.join(held)}" if held else "ready"
        after = f" (after {', '.join(ticket.start_after)})" if ticket.start_after else ""
        lines.append(f"{ticket.key} [{state}] {ticket.title}{after}")
        lines.append(f"   {ticket.outcome}")
    return lines


def _question(decision: Decision) -> list[str]:
    options = sorted(decision.options, key=lambda o: o.id != decision.chose)
    lines = [f"{decision.id}. {decision.says}"]
    for letter, option in zip(_LETTERS, options, strict=False):
        mark = f" (recommended: {decision.why})" if option.id == decision.chose else ""
        lines.append(f"{letter}. {option.label}{mark}")
    return lines


def digest(record: Record, verdict: Verdict) -> str:
    """The owner's message: what was heard, what was ticketed, what was decided for him and what he is asked."""
    by_id = {d.id: d for d in record.decisions}
    lines: list[str] = []
    if verdict.findings:
        lines.append(f"NOT READY: {len(verdict.findings)} findings")
        lines += [f"{f.rule} {f.where}: {f.why}" for f in verdict.findings]
    lines += _heard(record)
    sections = [
        ("Names I corrected by guess:", [f"{r.heard} -> {r.meant}" for r in record.repairs if r.basis == "guess"]),
        ("Tickets:", _tickets(record, verdict)),
        ("Decided by me, say no to change:", [f"{d.id} {d.says} -> {_chosen(d)}" for d in record.decisions if d.kind == "default"]),
        ("Questions (say yes to accept):", [line for d in verdict.asked for line in _question(by_id[d])]),
        ("Also waiting, not asked yet:", [f"{d} {by_id[d].says}" for d in verdict.parked]),
        ("Could not check:", list(record.unchecked)),
    ]
    for head, body in sections:
        if body:
            lines += [head, *body]
    return "\n".join(lines) + "\n"
