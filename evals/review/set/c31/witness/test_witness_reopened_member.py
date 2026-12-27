"""Witness: `put --preview` names the member that reopens the card, not every member of the batch.

Place under tests/review/ and run. Passes on the original commit, fails on the patched tree.
"""

from pathlib import Path

import any_yaml
from tests.review.test_v3_question_meaning import answered

from ogy.adapters.cli import run
from ogy.entries.fingerprints import fingerprint
from ogy.entries.model import record_data
from ogy.storage.snapshot import load


def test_preview_names_only_the_member_that_reopens_the_card(tmp_path, capsys):
    root = tmp_path / "entries"
    answered(root)
    entries = load(root).entries
    batch = {
        "members": [
            {"address": "area/work", "patch": {"says": "Work, reworded."}},
            {"address": "decision/policy", "patch": {"says": "Which hold policy?"}},
        ],
        "inspection": {
            "targets": [
                {"address": address, "seen": fingerprint(record_data(entries[address]))}
                for address in ("area/work", "decision/policy")
            ]
        },
    }
    file = Path(tmp_path) / "batch.yml"
    any_yaml.replace(file, batch)
    capsys.readouterr()
    assert run(["put", str(root), "--file", str(file), "--preview"]) == 0
    out = capsys.readouterr().out
    line = next(line for line in out.splitlines() if line.startswith("reopens decision/policy"))
    assert line.startswith("reopens decision/policy by decision/policy patch:"), line
    assert "area/work patch" not in line, line
