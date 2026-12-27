"""Read which tests passed and failed from what a test run leaves behind: a probe file, JUnit XML, Jest JSON, or its output.

Structured sources win; the output is only parsed when none exists. A run nothing can be read from has no tests here, and
the verdict then rests on the exit code alone and says so.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from xml.etree import ElementTree as ET  # the XML is written by the test tools onboarding itself just ran

__all__ = ["PROBE_PLUGIN", "collect", "from_output"]

type Tests = dict[str, tuple[str, float]]

_RANK = {"failed": 3, "passed": 2, "skipped": 1}
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", ".tox", "__pycache__", ".mypy_cache", ".ruff_cache", ".cache"}
_CARGO = re.compile(r"^test (.+?) \.\.\. (ok|FAILED|ignored)\b")
_TAP = re.compile(r"^(not ok|ok) \d+(?: -)? ?(.*)$")
_GO_STATUS = {"pass": "passed", "fail": "failed", "skip": "skipped"}
_JEST_STATUS = {"passed": "passed", "failed": "failed", "pending": "skipped", "skipped": "skipped", "todo": "skipped"}

# A pytest plugin, loaded through PYTEST_ADDOPTS, that writes one line per finished test. It works through any wrapper
# (just, make, tox, uv run) and across several pytest processes, which a single --junitxml path does not.
PROBE_PLUGIN = """\
import json
import os


class _Probe:
    def __init__(self, config):
        root = os.environ.get("YOSE_PROBE_ROOT", "")
        rel = os.path.relpath(os.path.realpath(str(config.rootpath)), os.path.realpath(root)) if root else "."
        if rel.startswith(".."):
            raise OSError("a pytest run outside the checkout (a test that starts pytest itself): not this repository's tests")
        self.prefix = "" if rel == "." else rel + "/"
        self.file = open(os.path.join(os.environ["YOSE_PROBE_DIR"], "probe-%d.jsonl" % os.getpid()), "a", encoding="utf-8")

    def _write(self, nodeid, outcome, seconds):
        self.file.write(json.dumps({"id": self.prefix + nodeid, "outcome": outcome, "seconds": seconds}) + "\\n")
        self.file.flush()

    def pytest_runtest_logreport(self, report):
        if report.when == "call" or report.outcome != "passed":
            self._write(report.nodeid, report.outcome, getattr(report, "duration", 0.0))

    def pytest_collectreport(self, report):
        if report.failed:
            self._write(report.nodeid or "collection", "failed", 0.0)


def pytest_configure(config):
    if os.environ.get("YOSE_PROBE_DIR") and not hasattr(config, "workerinput"):
        try:
            config.pluginmanager.register(_Probe(config), "yose-probe-writer")
        except OSError:
            pass  # the probe must never be the reason a run fails
"""


def _add(tests: Tests, name: str, outcome: str, seconds: float = 0.0) -> None:
    old = tests.get(name)
    if old is None or _RANK[outcome] > _RANK[old[0]]:
        tests[name] = (outcome, max(seconds, old[1] if old else 0.0))
    elif seconds > old[1]:
        tests[name] = (old[0], seconds)


def _number(value: object) -> float:
    try:
        return float(str(value))
    except ValueError:
        return 0.0


def _probe(probe_dir: Path) -> Tests:
    tests: Tests = {}
    for file in sorted(probe_dir.glob("probe-*.jsonl")):
        for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row: object = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("outcome") in _RANK:
                _add(tests, str(row.get("id")), str(row.get("outcome")), _number(row.get("seconds", 0)))
    return tests


def _junit_file(file: Path, tests: Tests) -> None:
    try:
        root = ET.parse(file).getroot()  # noqa: S314
    except (ET.ParseError, OSError):
        return
    for case in root.iter("testcase"):
        name = "::".join(part for part in (case.get("classname", ""), case.get("name", "")) if part)
        children = {child.tag for child in case}
        outcome = "failed" if children & {"failure", "error"} else "skipped" if "skipped" in children else "passed"
        _add(tests, name, outcome, _number(case.get("time", "0")))


def _junit(work: Path, probe_dir: Path, since: float) -> Tests:
    tests: Tests = {}
    for file in sorted(probe_dir.glob("*.xml")):
        _junit_file(file, tests)
    for folder, dirs, files in os.walk(work):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        reports = "surefire-reports" in folder or "test-results" in folder
        for name in files:
            if name.endswith(".xml") and (reports or name.startswith("TEST-") or name in {"junit.xml", "report.xml"}):
                path = work / folder / name
                if path.stat().st_mtime >= since:
                    _junit_file(path, tests)
    return tests


def _jest(probe_dir: Path) -> Tests:
    tests: Tests = {}
    for file in sorted(probe_dir.glob("jest-*.json")):
        try:
            report: object = json.loads(file.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            continue
        suites = report.get("testResults", []) if isinstance(report, dict) else []
        for suite in suites if isinstance(suites, list) else []:
            if not isinstance(suite, dict):
                continue
            where = Path(str(suite.get("name", ""))).name
            cases = suite.get("assertionResults", [])
            for case in cases if isinstance(cases, list) else []:
                if isinstance(case, dict) and str(case.get("status")) in _JEST_STATUS:
                    seconds = _number(case.get("duration") or 0) / 1000
                    _add(tests, f"{where}::{case.get('fullName')}", _JEST_STATUS[str(case.get("status"))], seconds)
            if suite.get("status") == "failed" and not cases:
                _add(tests, f"{where}::(suite failed to run)", "failed")
    return tests


def _go_line(line: str, tests: Tests) -> None:
    try:
        event: object = json.loads(line)
    except ValueError:
        return
    if not isinstance(event, dict) or str(event.get("Action")) not in _GO_STATUS:
        return
    package, test = str(event.get("Package", "")), event.get("Test")
    outcome = _GO_STATUS[str(event.get("Action"))]
    if test:
        _add(tests, f"{package}.{test}", outcome, _number(event.get("Elapsed", 0)))
    elif outcome == "failed":
        _add(tests, f"{package} (package)", "failed")


def from_output(text: str) -> Tests:
    """Tests named in a run's output: ``go test -json`` events, cargo's ``test x ... ok`` lines, TAP."""
    tests: Tests = {}
    for line in text.splitlines():
        if line.startswith('{"') and '"Action"' in line:
            _go_line(line, tests)
            continue
        cargo = _CARGO.match(line)
        if cargo:
            _add(tests, cargo.group(1), {"ok": "passed", "FAILED": "failed", "ignored": "skipped"}[cargo.group(2)])
            continue
        tap = _TAP.match(line)
        if tap:
            skipped = "# skip" in line.lower() or "# todo" in line.lower()
            _add(tests, tap.group(2).split(" # ")[0] or line, "skipped" if skipped else "failed" if tap.group(1) == "not ok" else "passed")
    # A go package that fails to build has failing events for the package and none for a test: keep that; drop a package
    # entry when its own tests already say what failed.
    named = {name.split(" (package)")[0] for name in tests if name.endswith(" (package)")}
    for package in named:
        if any(name.startswith(f"{package}.") and outcome == "failed" for name, (outcome, _) in tests.items()):
            del tests[f"{package} (package)"]
    return tests


def collect(work: Path, probe_dir: Path, output: str, since: float) -> Tests:
    """Every test this run reported, as id -> (passed | failed | skipped, seconds), then empty the probe folder."""
    tests = _probe(probe_dir)
    if not tests:
        tests = _junit(work, probe_dir, since)
        for name, (outcome, seconds) in _jest(probe_dir).items():
            _add(tests, name, outcome, seconds)
    if not tests:
        tests = from_output(output)
    for file in probe_dir.iterdir():
        if file.is_file():
            file.unlink()
    return tests
