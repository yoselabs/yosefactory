"""Export a run's journal from .yose/journal.sqlite as JSON the UI can load (stdlib only).

    python ui/tools/export_journal.py .yose/journal.sqlite [run-id] > journal.json

With no run id the most recent run is exported. Entries come out in journal order as
{run, fingerprint: {stage, version, input}, value, at}, the shape of @yose/contract JournalEntry.
"""

import json
import sqlite3
import sys


def export(path: str, run: str | None = None) -> list[dict]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    if run is None:
        row = con.execute("SELECT run FROM journal ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            return []
        run = row[0]
    rows = con.execute("SELECT stage, version, input, value, at FROM journal WHERE run = ? ORDER BY id", (run,)).fetchall()
    return [{"run": run, "fingerprint": {"stage": s, "version": v, "input": i}, "value": val, "at": at} for s, v, i, val, at in rows]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    json.dump(export(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None), sys.stdout, indent=1)
