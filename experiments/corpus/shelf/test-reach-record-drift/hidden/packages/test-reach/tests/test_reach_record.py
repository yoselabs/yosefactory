"""A recorded reach map (test file -> source files), refreshed by a command, diffed, and flagged when a file widens."""

import json
from pathlib import Path

import pytest

from test_reach import Reach, drift, load, record, save, to_file_map
from test_reach.__main__ import main


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def reach(*files: str) -> Reach:
    return Reach(frozenset(files), frozenset((f, "x") for f in files), True)


def test_to_file_map_unions_the_tests_of_one_file() -> None:
    got = to_file_map({"tests/a.py::t1": reach("s/x.py"), "tests/a.py::t2": reach("s/y.py"), "tests/b.py::t": reach("s/x.py")})
    assert got == {"tests/a.py": frozenset({"s/x.py", "s/y.py"}), "tests/b.py": frozenset({"s/x.py"})}


def test_drift_flags_growth_over_the_threshold_and_names_what_was_added() -> None:
    old = {"tests/a.py": frozenset({"s/x.py"}), "tests/b.py": frozenset({"s/x.py"})}
    new = {"tests/a.py": frozenset({"s/x.py", "s/y.py", "s/z.py"}), "tests/b.py": frozenset({"s/x.py", "s/y.py"})}
    flagged = drift(old, new, threshold=1)
    assert [(g.test_file, g.before, g.after, g.added) for g in flagged] == [("tests/a.py", 1, 3, ("s/y.py", "s/z.py"))]


def test_drift_ignores_shrinking_and_a_new_test_file_is_judged_from_zero() -> None:
    assert drift({"tests/a.py": frozenset({"s/x.py", "s/y.py"})}, {"tests/a.py": frozenset({"s/x.py"})}, threshold=0) == []
    assert [g.test_file for g in drift({}, {"tests/n.py": frozenset({"s/x.py", "s/y.py"})}, threshold=1)] == ["tests/n.py"]


def test_the_record_round_trips_as_stable_sorted_json(tmp_path: Path) -> None:
    path = tmp_path / "reach.json"
    data = {"tests/b.py": frozenset({"s/y.py", "s/x.py"}), "tests/a.py": frozenset({"s/x.py"})}
    save(path, data)
    assert load(path) == data
    assert path.read_text() == json.dumps({"tests/a.py": ["s/x.py"], "tests/b.py": ["s/x.py", "s/y.py"]}, indent=2) + "\n"


def test_record_measures_every_test_of_the_given_files(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "src/m.py": "def a():\n    return 1\n\n\ndef b():\n    return 2\n",
            "tests/test_m.py": "from m import a, b\n\n\ndef test_a():\n    assert a() == 1\n\n\ndef test_b():\n    assert b() == 2\n",
            "tests/test_none.py": "def test_nothing():\n    assert True\n",
        },
    )
    assert record(tmp_path, ["tests/test_m.py", "tests/test_none.py"]) == {
        "tests/test_m.py": frozenset({"src/m.py"}),
        "tests/test_none.py": frozenset(),
    }


def test_cli_records_then_reports_drift_with_a_failing_exit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(
        tmp_path,
        {
            "src/m.py": "def a():\n    return 1\n",
            "src/n.py": "def c():\n    return 3\n",
            "tests/test_m.py": "from m import a\n\n\ndef test_a():\n    assert a() == 1\n",
        },
    )
    out = tmp_path / "reach.json"
    assert main(["record", str(tmp_path), "--out", str(out), "tests/test_m.py"]) == 0
    assert load(out) == {"tests/test_m.py": frozenset({"src/m.py"})}
    assert main(["drift", str(tmp_path), "--baseline", str(out), "--threshold", "0", "tests/test_m.py"]) == 0
    write(tmp_path, {"tests/test_m.py": "from m import a\nfrom n import c\n\n\ndef test_a():\n    assert a() + c() == 4\n"})
    assert main(["drift", str(tmp_path), "--baseline", str(out), "--threshold", "0", "tests/test_m.py"]) == 1
    assert "tests/test_m.py: 1 -> 2 source files (+src/n.py)" in capsys.readouterr().out
