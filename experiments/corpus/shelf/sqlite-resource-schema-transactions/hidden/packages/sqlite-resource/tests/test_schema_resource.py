"""SqliteResource over an sqlite-store Schema: the gated open, serialized transactions, read-only open, async CAS."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

import pytest
from sqlite_resource import SqliteResource, StoreUnavailable
from sqlite_store import Schema, SchemaError, open_rw

DDL = "CREATE TABLE note (id TEXT PRIMARY KEY, body TEXT NOT NULL, rev INTEGER NOT NULL DEFAULT 0);"
SCHEMA = Schema(version=1, ddl=DDL, steps={}, name="notes", revisioned=frozenset({"note"}))
PAIR = Schema(
    version=1,
    ddl="CREATE TABLE pair (a TEXT, b TEXT, v TEXT, rev INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (a, b));",
    steps={},
    revisioned=frozenset({"pair"}),
)


async def test_open_creates_the_database_at_the_schema_version(tmp_path: Path) -> None:
    res = SqliteResource(tmp_path / "sub" / "n.db", schema=SCHEMA)
    async with res:
        assert await res.fetchone("PRAGMA user_version") == (1,)
        assert await res.fetchall("SELECT name FROM sqlite_master WHERE name='note'") == [("note",)]


async def test_the_connection_lives_in_one_worker_thread(tmp_path: Path) -> None:
    # aiosqlite runs the connector in its worker thread; sqlite3's thread check would raise if any use left it.
    async with SqliteResource(tmp_path / "n.db", schema=SCHEMA) as res:
        for _ in range(3):
            await res.fetchall("SELECT 1")
        assert threading.current_thread() is threading.main_thread()


async def test_a_newer_database_is_a_schema_error(tmp_path: Path) -> None:
    db = tmp_path / "n.db"
    newer = Schema(version=2, ddl=DDL, steps={}, name="notes")
    open_rw(db, newer).close()  # type: ignore[union-attr]
    with pytest.raises(SchemaError, match="update it"):
        await SqliteResource(db, schema=SCHEMA).ensure()


async def test_transaction_commits_and_rolls_back(tmp_path: Path) -> None:
    async with SqliteResource(tmp_path / "n.db", schema=SCHEMA) as res:
        async with res.transaction() as conn:
            await conn.execute("INSERT INTO note VALUES ('a', 'x', 0)")
        with pytest.raises(RuntimeError, match="boom"):
            async with res.transaction() as conn:
                await conn.execute("INSERT INTO note VALUES ('b', 'y', 0)")
                raise RuntimeError("boom")
        assert await res.fetchall("SELECT id FROM note") == [("a",)]
        assert not res.conn.in_transaction


async def test_a_second_transaction_waits_for_the_first(tmp_path: Path) -> None:
    order: list[str] = []
    async with SqliteResource(tmp_path / "n.db", schema=SCHEMA) as res:
        entered = asyncio.Event()
        release = asyncio.Event()

        async def first() -> None:
            async with res.transaction():
                order.append("first in")
                entered.set()
                await release.wait()
                order.append("first out")

        async def second() -> None:
            await entered.wait()
            async with res.transaction():
                order.append("second in")

        tasks = [asyncio.create_task(first()), asyncio.create_task(second())]
        await entered.wait()
        await asyncio.sleep(0)
        assert order == ["first in"]
        release.set()
        await asyncio.gather(*tasks)
    assert order == ["first in", "first out", "second in"]


async def test_a_read_never_sees_uncommitted_rows(tmp_path: Path) -> None:
    async with SqliteResource(tmp_path / "n.db", schema=SCHEMA) as res:
        entered = asyncio.Event()
        release = asyncio.Event()

        async def write() -> None:
            async with res.transaction() as conn:
                await conn.execute("INSERT INTO note VALUES ('a', 'x', 0)")
                entered.set()
                await release.wait()
                raise RuntimeError("abandon")

        task = asyncio.create_task(write())
        await entered.wait()
        reading = asyncio.create_task(res.fetchall("SELECT id FROM note"))
        release.set()
        with pytest.raises(RuntimeError, match="abandon"):
            await task
        assert await reading == []


async def test_a_cancelled_transaction_rolls_back(tmp_path: Path) -> None:
    async with SqliteResource(tmp_path / "n.db", schema=SCHEMA) as res:
        entered = asyncio.Event()

        async def write() -> None:
            async with res.transaction() as conn:
                await conn.execute("INSERT INTO note VALUES ('a', 'x', 0)")
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(write())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await res.fetchall("SELECT id FROM note") == []


async def test_a_database_error_evicts_so_the_next_use_reopens(tmp_path: Path) -> None:
    async with SqliteResource(tmp_path / "n.db", schema=SCHEMA) as res:
        first = res.conn
        with pytest.raises(sqlite3.IntegrityError):
            async with res.transaction() as conn:
                await conn.execute("INSERT INTO note VALUES ('a', NULL, 0)")
        assert await res.fetchall("SELECT 1") == [(1,)]
        assert res.conn is not first


async def test_cas_update_with_a_composite_key_and_a_condition(tmp_path: Path) -> None:
    async with SqliteResource(tmp_path / "p.db", schema=PAIR) as res:
        async with res.transaction() as conn:
            await conn.execute("INSERT INTO pair VALUES ('a', 'b', 'old', 0)")
            assert await res.cas_update("pair", ("a", "b"), ("a", "b"), 0, where="v=?", where_args=("old",), v="new")
            assert not await res.cas_update("pair", ("a", "b"), ("a", "b"), 0, v="stale")
            assert not await res.cas_update("pair", ("a", "b"), ("a", "b"), 1, where="v=?", where_args=("other",), v="no")
        assert await res.fetchone("SELECT v, rev FROM pair") == ("new", 1)


async def test_cas_update_refuses_outside_a_transaction_or_without_a_schema(tmp_path: Path) -> None:
    async with SqliteResource(tmp_path / "n.db", schema=SCHEMA) as res:
        with pytest.raises(ValueError, match="caller-owned transaction"):
            await res.cas_update("note", "id", "a", 0, body="x")
    async with SqliteResource(tmp_path / "plain.db") as plain:
        with pytest.raises(ValueError, match="needs a schema"):
            await plain.cas_update("note", "id", "a", 0, body="x")


async def test_read_only_opens_existing_storage_and_refuses_writes(tmp_path: Path) -> None:
    db = tmp_path / "n.db"
    async with SqliteResource(db, schema=SCHEMA) as writer:
        async with writer.transaction() as conn:
            await conn.execute("INSERT INTO note VALUES ('a', 'x', 0)")
        async with SqliteResource.read_only(db, SCHEMA) as reader:
            assert await reader.fetchall("SELECT id FROM note") == [("a",)]
            with pytest.raises(sqlite3.OperationalError):
                await reader.conn.execute("INSERT INTO note VALUES ('b', 'y', 0)")


async def test_read_only_on_a_missing_file_is_unavailable_and_creates_nothing(tmp_path: Path) -> None:
    db = tmp_path / "missing" / "n.db"
    with pytest.raises(StoreUnavailable, match="notes unavailable"):
        await SqliteResource.read_only(db, SCHEMA).ensure()
    assert not db.parent.exists()
