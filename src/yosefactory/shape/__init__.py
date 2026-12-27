"""The shape gate: load a shaped record (`yose.shaped/1`), judge its form, render tickets and the owner's digest."""

from __future__ import annotations

from yosefactory.shape.gate import judge
from yosefactory.shape.record import Record, RecordError, load
from yosefactory.shape.render import digest, ticket_body
from yosefactory.shape.verdict import Finding, TicketState, Verdict

__all__ = ["Finding", "Record", "RecordError", "TicketState", "Verdict", "digest", "judge", "load", "ticket_body"]
