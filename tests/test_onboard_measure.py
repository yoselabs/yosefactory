"""Onboarding measures a repository's check before trusting it: already failing, flaky, blind, red, or too slow."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from any_repo_detect import Command, Detection
from any_sandbox import check as sandbox_check

from yosefactory.app import ALIASES, app
from yosefactory.onboard import Options, check, onboard
from yosefactory.onboard.measure import _run, environment
from yosefactory.onboard.model import Measurement, Step, TestRun
from yosefactory.onboard.verdict import classify, judge

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


AMBIENT = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""), "GH_TOKEN": "secret", "MY_API_KEY": "secret"}
PYTEST = f"{sys.executable} -m pytest -q -p no:cacheprovider"
FILLER = "\n".join(f"# line {n} of padding so the file is big enough to be a canary" for n in range(6))
TESTS = """\
import os
import pathlib

import calc

FLIP = pathlib.Path({flip!r})


def test_add():
    assert calc.add(2, 2) == 4


def test_only_on_windows():
    assert os.sep == "\\\\"


def test_changes_its_mind():
    first = not FLIP.exists()
    FLIP.write_text("seen")
    assert not first


def test_no_secrets_reach_the_code():
    assert "GH_TOKEN" not in os.environ and "MY_API_KEY" not in os.environ
"""


def _git(repo: Path, *args: str) -> None:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@x",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@x",
        "PATH": AMBIENT["PATH"],
    }
    subprocess.run(("git", *args), cwd=repo, check=True, env=env, capture_output=True)


def _repo(tmp_path: Path, files: Mapping[str, str]) -> Path:
    repo = tmp_path / "repo"
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "first")
    return repo


def _python_repo(tmp_path: Path) -> Path:
    files = {
        "pyproject.toml": "[project]\nname = 'made-up'\nversion = '0'\n",
        "conftest.py": "",
        "calc.py": f"def add(a, b):\n    return a + b\n{FILLER}\n",
        "orphan.py": f"def nobody_tests_this():\n    return 1\n{FILLER}\n",
        "tests/test_calc.py": TESTS.format(flip=".flip"),
    }
    return _repo(tmp_path, files)


def test_a_broken_and_flaky_baseline_is_named_set_aside_and_still_ready(tmp_path: Path) -> None:
    repo = _python_repo(tmp_path)
    done = onboard(str(repo), ambient=AMBIENT, options=Options(canaries=2), install="true", test=PYTEST)
    verdict = done.verdict
    assert verdict.state == "ready_with_baseline"
    assert verdict.known_failing == ("tests/test_calc.py::test_only_on_windows",)
    assert verdict.flaky == ("tests/test_calc.py::test_changes_its_mind",)
    assert verdict.tests == 4
    assert done.measured is not None
    assert {c.path: c.noticed for c in done.measured.canaries} == {"calc.py": True, "orphan.py": False}
    assert {f.code for f in verdict.findings} >= {"already-failing", "flaky", "blind-spots", "no-lock-file"}
    assert not verdict.blockers
    page = (repo / ".yose" / "onboard" / "report.md").read_text(encoding="utf-8")
    assert "Ready, with a baseline" in page
    assert "NOT noticed: `orphan.py`" in page
    assert (repo / "calc.py").read_text(encoding="utf-8").startswith("def add")  # the person's checkout is untouched
    assert subprocess.run(("git", "status", "--porcelain"), cwd=repo, check=True, capture_output=True, text=True).stdout == ""

    # Later runs are judged against that baseline: the old failure passes the check, a new one does not.
    (repo / ".flip").write_text("seen")  # later runs keep their state inside their own checkout
    again = check(repo, ambient=AMBIENT)
    assert again.ok
    assert again.reason == "only the 1 failure(s) the baseline already has"
    (repo / "tests" / "test_new.py").write_text("def test_agent_broke_this():\n    assert False\n", encoding="utf-8")
    broken = check(repo, ambient=AMBIENT)
    assert not broken.ok
    assert broken.new_failures == ("tests/test_new.py::test_agent_broke_this",)
    (repo / "tests" / "test_new.py").unlink()
    fixed = (repo / "tests" / "test_calc.py").read_text(encoding="utf-8").replace('os.sep == "\\\\"', "os.sep")
    (repo / "tests" / "test_calc.py").write_text(fixed, encoding="utf-8")
    healed = check(repo, ambient=AMBIENT)
    assert healed.ok
    assert healed.fixed == ("tests/test_calc.py::test_only_on_windows",)


def test_a_check_that_stays_green_when_the_code_is_broken_is_not_ready(tmp_path: Path) -> None:
    done = onboard(str(_python_repo(tmp_path)), ambient=AMBIENT, options=Options(runs=2, canaries=2), install="true", test="true")
    assert done.verdict.state == "not_ready"
    assert [f.code for f in done.verdict.blockers] == ["blind"]
    assert "exit-code-only" in {f.code for f in done.verdict.findings}


def test_a_check_that_hides_failing_tests_behind_exit_zero_is_not_ready(tmp_path: Path) -> None:
    hidden = f"bash -c '{PYTEST}; true'"
    done = onboard(str(_python_repo(tmp_path)), ambient=AMBIENT, options=Options(runs=1, canaries=0), install="true", test=hidden)
    assert "failures-swallowed" in {f.code for f in done.verdict.blockers}


def test_a_check_that_never_finishes_is_killed_with_its_children_and_reported(tmp_path: Path) -> None:
    done = onboard(
        str(_python_repo(tmp_path)), ambient=AMBIENT, options=Options(timeout_s=1), install="true", test="bash -c 'sleep 60 & wait'"
    )
    assert [f.code for f in done.verdict.blockers] == ["tests-timeout"]
    assert done.measured is not None
    assert len(done.measured.runs) == 1  # a timeout is not repeated


def test_a_failing_install_stops_there_with_its_output(tmp_path: Path) -> None:
    done = onboard(str(_python_repo(tmp_path)), ambient=AMBIENT, install="bash -c 'echo no network; exit 3'", test=PYTEST)
    (blocker,) = done.verdict.blockers
    assert blocker.code == "install-failed"
    assert "no network" in blocker.detail
    assert done.measured is not None
    assert done.measured.runs == ()
    assert not (done.out / "baseline.json").exists()


def _fake(argv: tuple[str, ...], cwd: Path, env: Mapping[str, str], timeout: float, log: Path) -> tuple[int | None, float]:
    """`just check` dies in a lint step and names no test; `uv run pytest` reports two passing tests through the probe."""
    if "check" in argv:
        log.write_text("beads-lint: bd is not installed\nerror: recipe `beads-lint` failed\n", encoding="utf-8")
        return 2, 0.5
    log.write_text("ok\n", encoding="utf-8")
    if "pytest" in argv:
        broken = (cwd / "calc.py").read_text(encoding="utf-8").startswith("<<<<<<<")
        rows = [
            {"id": "t.py::a", "outcome": "failed" if broken else "passed", "seconds": 0.1},
            {"id": "t.py::b", "outcome": "passed", "seconds": 2},
        ]
        (log.parent.parent / "probe" / "probe-1.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        return (1 if broken else 0), 1.0
    return 0, 0.1


def test_a_red_check_that_names_no_tests_blocks_and_the_next_candidate_is_measured_too(tmp_path: Path) -> None:
    files = {
        "justfile": "check:\n    lint && pytest\n",
        "pyproject.toml": "[project]\nname='x'\n",
        "uv.lock": "rust-just",
        "calc.py": f"def add(a, b):\n    return a + b\n{FILLER}\n",
    }
    done = onboard(str(_repo(tmp_path, files)), ambient=AMBIENT, options=Options(canaries=1), run=_fake)
    assert done.verdict.state == "not_ready"
    assert [f.code for f in done.verdict.blockers] == ["red-unnamed"]
    assert "bd is not installed" in done.verdict.blockers[0].detail
    ((command, narrower),) = done.fallbacks
    assert command.argv == ("uv", "run", "pytest")
    assert narrower.state == "ready"
    assert narrower.tests == 2
    page = (done.out / "report.md").read_text(encoding="utf-8")
    assert "## Also measured: `uv run pytest`" in page
    assert 'yose onboard --test "uv run pytest"' in page


def _cargo(argv: tuple[str, ...], cwd: Path, env: Mapping[str, str], timeout: float, log: Path) -> tuple[int | None, float]:
    """A suite that is always red (one known failure); with a source file broken it does not compile and names no test at all."""
    if argv == ("true",):
        return 0, 0.0
    broken = env.get("UV_BROKEN") == "1" or (cwd / "calc.py").read_text(encoding="utf-8").startswith("<<<<<<<")
    log.write_text(
        "error: could not compile\n"
        if broken
        else "test a ... ok\ntest b ... ok\ntest c ... ok\ntest d ... ok\ntest only_on_windows ... FAILED\n",
        encoding="utf-8",
    )
    return 101, 0.1


def test_with_a_red_baseline_a_canary_is_noticed_when_tests_that_passed_stop_passing(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"Makefile": "test:\n\tcargo test\n", "calc.py": f"x = 1\n{FILLER}\n", "pyproject.toml": "", "uv.lock": ""})
    done = onboard(str(repo), ambient=AMBIENT, options=Options(runs=2, canaries=1), install="true", run=_cargo)
    assert done.measured is not None
    (canary,) = done.measured.canaries
    assert canary.noticed
    assert canary.how == "4 test(s) that always passed no longer did"
    assert done.verdict.known_failing == ("only_on_windows",)

    # The same holds for the later check: a run that dies before its tests is not "only the old failures".
    result = check(repo, ambient={**AMBIENT, "UV_BROKEN": "1"}, run=_cargo)
    assert not result.ok
    assert "only 0 of the baseline's 5 tests ran" in result.reason


def _affected(argv: tuple[str, ...], cwd: Path, env: Mapping[str, str], timeout: float, log: Path) -> tuple[int | None, float]:
    """`make test` runs only the tests of changed files, so nothing on a clean tree; `uv run pytest` runs them all."""
    log.write_text("ok\n", encoding="utf-8")
    changed = (cwd / "calc.py").read_text(encoding="utf-8").startswith("<<<<<<<")
    if argv != ("true",) and (changed or "pytest" in argv):
        row = {"id": "t.py::a", "outcome": "failed" if changed else "passed", "seconds": 0.1}
        (log.parent.parent / "probe" / "probe-1.jsonl").write_text(json.dumps(row), encoding="utf-8")
    return (1 if changed and argv != ("true",) else 0), 0.1


def test_a_check_that_only_tests_what_changed_measured_nothing_and_the_full_suite_is_tried_next(tmp_path: Path) -> None:
    files = {"Makefile": "test:\n\taffected-only\n", "calc.py": f"x = 1\n{FILLER}\n", "pyproject.toml": "", "uv.lock": ""}
    done = onboard(str(_repo(tmp_path, files)), ambient=AMBIENT, options=Options(runs=2, canaries=1), install="true", run=_affected)
    assert [f.code for f in done.verdict.blockers] == ["vacuous"]
    ((command, full),) = done.fallbacks
    assert command.argv == ("uv", "run", "pytest")
    assert full.state == "ready"


def test_the_time_budget_cuts_repeats_and_says_so(tmp_path: Path) -> None:
    done = onboard(str(_python_repo(tmp_path)), ambient=AMBIENT, options=Options(budget_s=0), install="true", test=PYTEST)
    assert done.measured is not None
    assert len(done.measured.runs) == 1
    assert "one-run" in {f.code for f in done.verdict.findings}
    assert any("Time budget" in f.title for f in done.verdict.findings)


async def test_the_command_line_looks_without_running_and_checks_without_a_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path, {"go.mod": "module x\n", "x.go": "package x\n"})
    code = await (await app.cli(aliases=ALIASES)).run(["onboard", "--repo", str(repo), "--look-only"])
    out = json.loads(capsys.readouterr().out)
    assert code == (1 if out["state"] == "not_ready" else 0)  # not_ready where go is not installed
    assert out["test"] == ["go", "test", "./..."]
    assert "```toml" in (repo / ".yose" / "onboard" / "report.md").read_text(encoding="utf-8")
    assert (repo / ".yose" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    code = await (await app.cli(aliases=ALIASES)).run(["baseline", "check", "--repo", str(repo)])
    assert code == 1  # a gate: red exits non-zero
    assert "no baseline" in json.loads(capsys.readouterr().out)["reason"]


def _runs(codes: list[int | None], tests: list[dict[str, str]]) -> tuple[TestRun, ...]:
    return tuple(TestRun(Step(("t",), code, 1.0, "log"), seen) for code, seen in zip(codes, tests, strict=True))


def test_a_run_that_died_early_does_not_turn_the_tests_it_skipped_into_flaky_ones() -> None:
    every = {f"t{n}": "passed" for n in range(100)}
    few = {f"t{n}": "passed" for n in range(10)}
    runs = _runs([0, 137, 0], [every, few, every])
    assert classify(runs) == ((), ())
    verdict = judge(Detection(test=Command(("t",), "")), Measurement(runs=runs), Options())
    assert verdict.state == "not_ready"
    assert [f.code for f in verdict.blockers] == ["red-outside-tests"]
    assert "in 1 of 3 runs" in verdict.blockers[0].title


def test_a_check_that_is_red_or_killed_only_sometimes_is_not_ready() -> None:
    every = {"a": "passed"}
    cases: list[list[int | None]] = [[0, None, None], [0, 1, 1]]
    for codes in cases:
        verdict = judge(Detection(test=Command(("t",), "")), Measurement(runs=_runs(codes, [every, every, every])), Options())
        assert verdict.state == "not_ready", codes
    named = _runs([0, 1, 0], [every, {"a": "failed"}, every])  # red with a named failure is a flaky test, not a blocker
    assert judge(Detection(test=Command(("t",), "")), Measurement(runs=named), Options()).state == "ready_with_baseline"


def test_an_onboarding_that_cannot_measure_removes_the_old_baseline_and_a_not_ready_one_is_refused(tmp_path: Path) -> None:
    repo = _python_repo(tmp_path)
    onboard(str(repo), ambient=AMBIENT, options=Options(runs=1, canaries=0), install="true", test=PYTEST)
    file = repo / ".yose" / "onboard" / "baseline.json"
    assert file.exists()
    record = json.loads(file.read_text(encoding="utf-8"))
    file.write_text(json.dumps({**record, "state": "not_ready"}), encoding="utf-8")
    assert "not ready" in check(repo, ambient=AMBIENT).reason
    onboard(str(repo), ambient=AMBIENT, install="false", test=PYTEST)
    assert not file.exists()


def test_secrets_and_passwords_in_urls_do_not_reach_the_code_and_proxy_settings_do(tmp_path: Path) -> None:
    ambient = {
        "PATH": "/bin",
        "GOOGLE_API_KEY": "x",
        "NPM_CONFIG__AUTH": "x",
        "MAVEN_PASS": "x",
        "UV_INDEX_URL": "https://me:hunter2@pypi.example/simple",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.sslCAInfo",
        "GIT_CONFIG_VALUE_0": "/ca.pem",
        "GIT_CONFIG_VALUE_1": "Authorization: Bearer x",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "GOPROXY": "https://proxy.golang.org",
        "_JAVA_OPTIONS": "-Dx",
    }
    env = environment(ambient, tmp_path, tmp_path, tmp_path)
    assert {k for k in env if k in ambient} == {
        "PATH", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "HTTPS_PROXY", "GOPROXY", "_JAVA_OPTIONS"
    }  # fmt: skip


def test_a_check_that_skips_what_already_passed_is_said_so_and_its_tests_are_not_called_flaky() -> None:
    every = {f"t{n}": "passed" for n in range(40)}
    verdict = judge(Detection(test=Command(("t",), "")), Measurement(runs=_runs([0, 0, 0], [every, {}, {}])), Options())
    assert verdict.state == "ready"
    assert verdict.flaky == ()
    assert {f.code for f in verdict.findings} == {"repeats-skipped", "one-run"}


def test_measurement_cannot_read_home_or_write_next_to_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if why := sandbox_check():
        pytest.skip(why)
    home, work = tmp_path / "home", tmp_path / "checkout"
    home.mkdir()
    work.mkdir()
    (home / "private").write_text("secret")
    monkeypatch.setenv("HOME", str(home))
    log = tmp_path / "measurement.log"
    code, _ = _run(("sh", "-c", f"test ! -r {home}/private && {{ touch {tmp_path}/escape || true; }}"), work, dict(os.environ), 10, log)
    assert code == 0, log.read_text()
    assert not (tmp_path / "escape").exists()
