"""Onboarding reads individual tests from whatever a test tool leaves: output lines, JUnit XML, Jest JSON, the pytest probe."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from yosefactory.onboard.results import collect, from_output

if TYPE_CHECKING:
    from pathlib import Path

GO = """\
{"Time":"t","Action":"run","Package":"x/a","Test":"TestOk"}
{"Time":"t","Action":"pass","Package":"x/a","Test":"TestOk","Elapsed":0.5}
{"Time":"t","Action":"fail","Package":"x/a","Test":"TestBad","Elapsed":0.1}
{"Time":"t","Action":"skip","Package":"x/a","Test":"TestSkip","Elapsed":0}
{"Time":"t","Action":"fail","Package":"x/a","Elapsed":0.7}
{"Time":"t","Action":"fail","Package":"x/broken","Elapsed":0}
"""
CARGO = """\
running 3 tests
test tests::adds ... ok
test tests::breaks ... FAILED
test tests::later ... ignored
test src/lib.rs - add (line 3) ... ok
test result: FAILED. 2 passed; 1 failed
"""
TAP = "TAP version 13\nok 1 - adds\nnot ok 2 - breaks\nok 3 - later # SKIP not yet\n    ok 1 - nested is ignored\n1..3\n"
JUNIT = """<testsuites><testsuite name="s">
<testcase classname="a.B" name="ok" time="0.25"/>
<testcase classname="a.B" name="bad"><failure message="m">x</failure></testcase>
<testcase classname="a.B" name="err"><error/></testcase>
<testcase classname="a.B" name="skip"><skipped/></testcase>
</testsuite></testsuites>"""


def test_go_events_name_tests_and_a_package_that_failed_without_one() -> None:
    tests = from_output(GO)
    assert {name: outcome for name, (outcome, _) in tests.items()} == {
        "x/a.TestOk": "passed",
        "x/a.TestBad": "failed",
        "x/a.TestSkip": "skipped",
        "x/broken (package)": "failed",  # did not build: no test to blame, so the package is named
    }
    assert tests["x/a.TestOk"][1] == 0.5


def test_cargo_and_tap_lines_are_read_from_plain_output() -> None:
    cargo = {name: outcome for name, (outcome, _) in from_output(CARGO).items()}
    assert cargo == {"tests::adds": "passed", "tests::breaks": "failed", "tests::later": "skipped", "src/lib.rs - add (line 3)": "passed"}
    tap = {name: outcome for name, (outcome, _) in from_output(TAP).items()}
    assert tap == {"adds": "passed", "breaks": "failed", "later": "skipped"}


def test_junit_files_written_during_the_run_are_read_and_older_ones_are_not(tmp_path: Path) -> None:
    work, probe = tmp_path / "work", tmp_path / "probe"
    reports = work / "target" / "surefire-reports"
    reports.mkdir(parents=True)
    probe.mkdir()
    (reports / "TEST-a.xml").write_text(JUNIT, encoding="utf-8")
    tests = collect(work, probe, "", time.time() - 5)
    assert {name: outcome for name, (outcome, _) in tests.items()} == {
        "a.B::ok": "passed",
        "a.B::bad": "failed",
        "a.B::err": "failed",
        "a.B::skip": "skipped",
    }
    assert collect(work, probe, "", time.time() + 5) == {}


def test_the_probe_wins_over_output_and_the_folder_is_emptied_for_the_next_run(tmp_path: Path) -> None:
    probe = tmp_path / "probe"
    probe.mkdir()
    rows = [{"id": "t.py::a", "outcome": "passed", "seconds": 1.5}, {"id": "t.py::a", "outcome": "failed", "seconds": 0.1}]
    (probe / "probe-1.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    assert collect(tmp_path, probe, TAP, 0) == {"t.py::a": ("failed", 1.5)}  # a teardown failure after a pass is a failure
    assert list(probe.iterdir()) == []
    assert set(collect(tmp_path, probe, TAP, 0)) == {"adds", "breaks", "later"}


def test_jest_json_is_read_including_a_suite_that_could_not_start(tmp_path: Path) -> None:
    none: list[object] = []
    report = {
        "testResults": [
            {"name": "/r/a.test.js", "status": "failed", "assertionResults": [{"fullName": "adds", "status": "passed", "duration": 20}]},
            {"name": "/r/b.test.js", "status": "failed", "assertionResults": none},
        ]
    }
    (tmp_path / "jest-1.json").write_text(json.dumps(report), encoding="utf-8")
    assert collect(tmp_path, tmp_path, "", 0) == {"a.test.js::adds": ("passed", 0.02), "b.test.js::(suite failed to run)": ("failed", 0.0)}
