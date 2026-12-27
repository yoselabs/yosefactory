"""The intent review (`yose.review/1`): a second reader's opinion of a shaped record, loaded as strictly as the record."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from yosefactory.shape.record import INTENT_KINDS, parse, unique

if TYPE_CHECKING:
    from yosefactory.shape.record import Node

__all__ = ["Ask", "DecisionReview", "Missed", "Review", "TicketReview", "load"]

SCHEMA = "yose.review/1"
TICKET_VERDICTS = ("matches", "distorts", "not-asked")
DECISION_VERDICTS = ("fine", "should-ask", "should-default", "wrong-pick")


@dataclass(frozen=True, slots=True)
class Ask:
    id: str
    quote: str
    says: str
    kind: str


@dataclass(frozen=True, slots=True)
class TicketReview:
    key: str
    verdict: str
    asks: tuple[str, ...]
    why: str


@dataclass(frozen=True, slots=True)
class Missed:
    ask: str
    why: str


@dataclass(frozen=True, slots=True)
class DecisionReview:
    id: str
    verdict: str
    why: str


@dataclass(frozen=True, slots=True)
class Review:
    schema: str
    intake: str
    record_sha256: str
    asks: tuple[Ask, ...]
    tickets: tuple[TicketReview, ...]
    missed: tuple[Missed, ...]
    decisions: tuple[DecisionReview, ...]


def _ask(n: Node) -> Ask:
    out = Ask(n.text("id"), n.text("quote"), n.text("says"), n.text("kind", enum=INTENT_KINDS))
    n.done()
    return out


def _ticket(n: Node) -> TicketReview:
    out = TicketReview(n.text("key"), n.text("verdict", enum=TICKET_VERDICTS), n.texts("asks", required=True), n.text("why"))
    n.done()
    return out


def _missed(n: Node) -> Missed:
    out = Missed(n.text("ask"), n.text("why"))
    n.done()
    return out


def _decision(n: Node) -> DecisionReview:
    out = DecisionReview(n.text("id"), n.text("verdict", enum=DECISION_VERDICTS), n.text("why"))
    n.done()
    return out


def load(text: str) -> Review:
    """Parse one review; what :func:`yosefactory.shape.record.load` refuses in a record is refused here."""
    n = parse(text, "review")
    review = Review(
        schema=n.text("schema", enum=(SCHEMA,)),
        intake=n.text("intake"),
        record_sha256=n.text("record_sha256"),
        asks=tuple(_ask(a) for a in n.nodes("asks", required=True)),
        tickets=tuple(_ticket(t) for t in n.nodes("tickets", required=True)),
        missed=tuple(_missed(m) for m in n.nodes("missed", required=True)),
        decisions=tuple(_decision(d) for d in n.nodes("decisions", required=True)),
    )
    n.done()
    unique("asks", "id", (a.id for a in review.asks))
    unique("tickets", "key", (t.key for t in review.tickets))
    unique("decisions", "id", (d.id for d in review.decisions))
    return review
