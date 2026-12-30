from __future__ import annotations

import sqlite3
from dataclasses import astuple, dataclass
from itertools import starmap
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["ACTIVE", "Store", "Work"]

ACTIVE = ("claiming", "queued", "running")


@dataclass(frozen=True, slots=True)
class Work:
    ticket: str
    fingerprint: str
    state: str
    attempt: int = 1
    launches: int = 0
    crashes: int = 0
    since: float = 0.0
    wake_at: float | None = None
    wait: str = ""
    note: str = ""

    @property
    def run_id(self) -> str:
        safe = "".join(c if c.isalnum() or c in "-_." else "-" for c in self.ticket)
        return f"{safe}-{self.attempt}"


_SCHEMA = """
create table if not exists work (
  ticket text primary key, fingerprint text not null, state text not null, attempt integer not null, launches integer not null,
  crashes integer not null, since real not null, wake_at real, wait text not null, note text not null
);
create table if not exists meta (name text primary key, value text not null);
"""


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self._db.execute("pragma journal_mode=wal")
        self._db.execute("pragma synchronous=full")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def put(self, work: Work) -> Work:
        self._db.execute(
            "insert or replace into work (ticket, fingerprint, state, attempt, launches, crashes, since, wake_at, wait, note) "
            "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            astuple(work),
        )
        return work

    def delete(self, ticket: str) -> None:
        self._db.execute("delete from work where ticket = ?", (ticket,))

    def get(self, ticket: str) -> Work | None:
        rows = self._rows(ticket)
        return rows[0] if rows else None

    def all(self) -> list[Work]:
        return self._rows()

    def active(self) -> list[Work]:
        return [w for w in self.all() if w.state in ACTIVE]

    def _rows(self, ticket: str | None = None) -> list[Work]:
        query = "select ticket, fingerprint, state, attempt, launches, crashes, since, wake_at, wait, note from work "
        found = (
            self._db.execute(query + "order by since, ticket")
            if ticket is None
            else self._db.execute(query + "where ticket = ? order by since, ticket", (ticket,))
        )
        return list(starmap(Work, found.fetchall()))

    def meta(self, name: str, default: str = "") -> str:
        row = self._db.execute("select value from meta where name = ?", (name,)).fetchone()
        return str(row[0]) if row else default

    def set_meta(self, name: str, value: str) -> None:
        self._db.execute("insert or replace into meta (name, value) values (?, ?)", (name, value))
