"""The shape gate: load a shaped record (`yose.shaped/1`) and its review (`yose.review/1`), judge them, render tickets and digests."""

from __future__ import annotations

from yosefactory.shape.gate import judge
from yosefactory.shape.record import Record, RecordError, load
from yosefactory.shape.render import digest, full_digest, ticket_body
from yosefactory.shape.review import Review
from yosefactory.shape.review import load as load_review
from yosefactory.shape.verdict import Finding, TicketState, Verdict

__all__ = [
    "Finding",
    "Record",
    "RecordError",
    "Review",
    "TicketState",
    "Verdict",
    "digest",
    "full_digest",
    "judge",
    "load",
    "load_review",
    "ticket_body",
]
