"""What the loop remembers between ticks and across a crash: one row per ticket in ``<repo>/.yose/loop/loop.sqlite``.

The row is the loop's only memory. Nothing about a ticket is kept in the loop's process, so a loop that is killed and started
again reads the same rows and goes on. ``running`` is an intent, not a fact: whether a run's process is alive is asked of its
kernel lock (:mod:`yosefactory.loop.procs`), which a dead process cannot keep.

States: ``claiming`` (the tracker claim is being taken) -> ``queued`` (ours; start it at ``wake_at``, now when empty) ->
``running`` -> ``done`` | ``parked`` (failed; a person must look) | ``lost`` (the tracker gave the ticket to someone else).
"""

from __future__ import annotations

import sqlite3
from dataclasses import astuple, dataclass, fields
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["ACTIVE", "Store", "Work"]

ACTIVE = ("claiming", "queued", "running")


@dataclass(frozen=True, slots=True)
class Work:
    ticket: str
    fingerprint: str  # of the ticket text this row is for; a parked ticket is tried again only when it changes
    state: str
    attempt: int = 1  # a new attempt is a new run id; a resume keeps it
    launches: int = 0  # processes started for this attempt
    crashes: int = 0  # launches that died without a result
    since: float = 0.0  # when the row entered its state
    wake_at: float | None = None
    wait: str = ""  # why a queued row waits: quota | backoff | slot | stopped
    note: str = ""

    @property
    def run_id(self) -> str:
        safe = "".join(c if c.isalnum() or c in "-_." else "-" for c in self.ticket)
        return f"{safe}-{self.attempt}"


_COLUMNS = tuple(f.name for f in fields(Work))
_SCHEMA = """
create table if not exists work (
  ticket text primary key, fingerprint text not null, state text not null, attempt integer not null, launches integer not null,
  crashes integer not null, since real not null, wake_at real, wait text not null, note text not null
);
create table if not exists meta (name text primary key, value text not null);
"""


class Store:
    """Every write is one committed statement (WAL, ``synchronous=FULL``): a row is either the old one or the new one."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self._db.execute("pragma journal_mode=wal")
        self._db.execute("pragma synchronous=full")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def put(self, work: Work) -> Work:
        marks = ",".join("?" * len(_COLUMNS))
        self._db.execute(f"insert or replace into work ({','.join(_COLUMNS)}) values ({marks})", astuple(work))  # noqa: S608
        return work

    def delete(self, ticket: str) -> None:
        self._db.execute("delete from work where ticket = ?", (ticket,))

    def get(self, ticket: str) -> Work | None:
        rows = self._rows("where ticket = ?", (ticket,))
        return rows[0] if rows else None

    def all(self) -> list[Work]:
        return self._rows("", ())

    def active(self) -> list[Work]:
        return [w for w in self.all() if w.state in ACTIVE]

    def _rows(self, where: str, args: tuple[object, ...]) -> list[Work]:
        found = self._db.execute(f"select {','.join(_COLUMNS)} from work {where} order by since, ticket", args)  # noqa: S608
        return [Work(*row) for row in found.fetchall()]

    def meta(self, name: str, default: str = "") -> str:
        row = self._db.execute("select value from meta where name = ?", (name,)).fetchone()
        return str(row[0]) if row else default

    def set_meta(self, name: str, value: str) -> None:
        self._db.execute("insert or replace into meta (name, value) values (?, ?)", (name, value))
