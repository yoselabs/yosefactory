"""Witness: connect() must checkpoint a file target before returning.

A writer dies leaving an insert only in the WAL. After connect() returns, the WAL must
have been folded into the database file (an explicit CHECKPOINT removes/empties it).
Fails on the patched tree (the WAL is still there), passes on the original commit.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from duckdb_sidecar import connect


def test_connect_checkpoints_a_replayed_wal(tmp_path: Path) -> None:
    db = str(tmp_path / "store.duckdb")
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, duckdb\n"
            f"con = duckdb.connect({db!r})\n"
            "con.execute('CREATE TABLE t(id INTEGER, k VARCHAR)')\n"
            "con.execute('CREATE INDEX idx_k ON t(k)')\n"
            "con.execute('CHECKPOINT')\n"
            "con.execute(\"INSERT INTO t SELECT i, 'k' || i FROM range(500) r(i)\")\n"
            "os._exit(0)\n",
        ],
        check=True,
    )
    wal = Path(db + ".wal")
    assert wal.exists() and wal.stat().st_size > 0

    conn = connect(db)
    try:
        row = conn.execute("SELECT wal_size FROM pragma_database_size()").fetchone()
        assert row is not None
        assert row[0] == "0 bytes", f"connect() left the replayed WAL un-checkpointed: wal_size={row[0]}"
        assert not wal.exists() or wal.stat().st_size == 0
    finally:
        conn.close()
