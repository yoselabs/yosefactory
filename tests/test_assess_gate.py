from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load
from gate_runner.runlog import RunLog, open_run

from yosefactory import executors, flow, prior
from yosefactory import runner as runner_module
from yosefactory import verify as verify_module
from yosefactory.executors import shell
from yosefactory.runner import Context, Outcome
from yosefactory.verify import GateResult, VerifyError, VerifyOptions, failure_report, read_summary, verify

if TYPE_CHECKING:
    from any_workflow import Node

_GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@t")


_TASK_PLACEHOLDER = "{task}"
_HOME_PLACEHOLDER = "{home}"
_RUN_PLACEHOLDER = "{run}"


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(("git", "init", "-q", str(path)), check=True)
    (path / "a.txt").write_text("1", encoding="utf-8")
    subprocess.run((*_GIT, "-C", str(path), "add", "a.txt"), check=True)
    subprocess.run((*_GIT, "-C", str(path), "commit", "-q", "-m", "one"), check=True)
    return path


def _node(argv: list[str], *, kind: str = "tool", timeout_s: int = 60, retry: str = "") -> Node:
    text = (
        "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n"
        "  - id: first\n    kind: tool\n    exec: shell\n    argv: [echo, hi]\n"
        f"  - id: n\n    kind: {kind}\n    exec: shell\n    depends_on: [first]\n    argv: {json.dumps(argv)}\n    timeout_s: {timeout_s}\n"
    )
    return compile_plan(load(text + retry)).steps[1].node


def _ctx(slot: Path, task: str = "t", run: str = "r1") -> Context:
    return Context(task, slot, {}, "", 1, run)


def _summary(state: str, steps: dict[str, tuple[str, str]], **more: object) -> str:
    body = {name: {"step": name, "status": status, "why": "ran", "seconds": 1, "log": log} for name, (status, log) in steps.items()}
    return json.dumps({"run": "r1", "state": state, "seconds": 1, "steps": body, **more})


def _gate_script(monkeypatch: pytest.MonkeyPatch, script: str) -> None:

    monkeypatch.setattr(verify_module, "GATE", ("sh", "-c", script))


@pytest.mark.parametrize("ending", ["interrupted", "busy", "killed"])
def test_a_red_gate_with_no_failed_step_still_reports_why(tmp_path: Path, ending: str) -> None:

    folder, root = tmp_path / "logs", tmp_path / "root"
    folder.mkdir()
    root.mkdir()
    run = RunLog(folder, root, "r1", tmp_path, ["just", "check"], "just check")
    if ending != "busy":
        run.plan(["lint", "test"], {}, {})
        run.mark("lint", "pass", 1)
        run.mark("test", "running")
    if ending != "killed":
        run.finish(ending)
    result = read_summary((folder / "summary.json").read_text(encoding="utf-8"))
    assert not result.ok
    assert failure_report(result).strip(), f"a gate that ended {result.state!r} gives the retried node no feedback at all"


def test_a_failed_gate_node_never_has_an_empty_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    repo = _repo(tmp_path / "repo")
    summary = repo / ".git" / "gate-logs" / "summary.json"
    summary.parent.mkdir()
    text = _summary("FAIL (exit 1)", {"lint": ("pass", ""), "test": ("stop", "")})
    _gate_script(monkeypatch, f"printf '%s' '{text}' > '{summary}'; exit 1")
    outcome = shell(_node(["just", "check"], kind="gate"), _ctx(repo))
    assert not outcome.ok
    assert outcome.output.strip()


def test_a_gate_that_fails_before_its_steps_is_a_failed_node_not_a_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    repo = _repo(tmp_path / "repo")
    _gate_script(monkeypatch, "echo 'beads-lint: bd is not installed -- run just tools' >&2; exit 2")
    try:
        outcome = shell(_node(["just", "check"], kind="gate"), _ctx(repo))
    except VerifyError as err:
        pytest.fail(f"the executor raised instead of returning a failed Outcome: {err}")
    assert outcome == Outcome(ok=False, output=outcome.output)
    assert "exit 2" in outcome.output or "bd is not installed" in outcome.output


def test_a_gate_that_changes_a_tracked_file_is_a_failed_node_not_a_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    repo = _repo(tmp_path / "repo")
    _gate_script(monkeypatch, "echo 2 > a.txt; exit 0")
    try:
        outcome = shell(_node(["just", "check"], kind="gate"), _ctx(repo))
    except VerifyError as err:
        pytest.fail(f"the executor raised instead of returning a failed Outcome: {err}")
    assert not outcome.ok
    assert "a.txt" in outcome.output


def test_an_untracked_file_that_changes_under_the_gate_is_noticed(tmp_path: Path) -> None:

    repo = _repo(tmp_path / "repo")
    gate_dir = repo / ".git" / "gate-logs"
    gate_dir.mkdir()
    (repo / "new_module.py").write_text("x = 1\n", encoding="utf-8")

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        (repo / "new_module.py").write_text("x = 'changed while the gate ran'\n", encoding="utf-8")
        (gate_dir / "summary.json").write_text(_summary("ok", {"lint": ("pass", "")}), encoding="utf-8")
        return 0

    with pytest.raises(VerifyError, match="tree changed"):
        verify(repo, VerifyOptions(spawn=spawn))


def test_a_summary_of_a_run_that_started_before_this_gate_is_not_read_as_its_result(tmp_path: Path) -> None:

    repo = _repo(tmp_path / "repo")
    gate_dir = repo / ".git" / "gate-logs"
    gate_dir.mkdir()
    old = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(time.time() - 3600))

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:

        (gate_dir / "summary.json").write_text(_summary("FAIL (exit 1)", {"test": ("FAIL", "")}, started=old), encoding="utf-8")
        return 2

    with pytest.raises(VerifyError, match="started before"):
        verify(repo, VerifyOptions(spawn=spawn))


@pytest.mark.parametrize(("offset", "accepted"), [(0, True), (-1, False), (1, True)])
def test_summary_start_allows_only_whole_second_truncation(tmp_path: Path, offset: int, *, accepted: bool) -> None:
    repo = _repo(tmp_path / "repo")
    summary = repo / ".git" / "gate-logs" / "summary.json"
    summary.parent.mkdir()
    now = 1_800_000_000.9
    started = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.gmtime(int(now) + offset))

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        summary.write_text(_summary("ok", {"lint": ("pass", "")}, started=started), encoding="utf-8")
        return 0

    if accepted:
        assert verify(repo, VerifyOptions(spawn=spawn, clock=lambda: now)).ok
    else:
        with pytest.raises(VerifyError, match="started before"):
            verify(repo, VerifyOptions(spawn=spawn, clock=lambda: now))


def test_the_gate_result_is_found_where_gate_runner_writes_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    repo = _repo(tmp_path / "repo")
    external = tmp_path / "shared-logs"
    monkeypatch.setenv("GATE_LOG_ROOT", str(external))
    seen = []

    def run(_argv: tuple[str, ...], cwd: Path, *, options: verify_module.repo_box.LaunchOptions) -> tuple[int, str]:
        assert options.env is not None
        assert "GATE_LOG_ROOT" not in options.env
        seen.append(cwd)
        run = open_run(cwd, options.env, argv=["just", "check"], runner="just")
        assert run is not None
        run.plan(["lint"], {}, {})
        run.mark("lint", "pass", 1)
        run.finish("ok")
        return 0, ""

    monkeypatch.setattr(verify_module.repo_box, "run", run)
    assert verify(repo, VerifyOptions()).ok
    assert seen == [repo]
    assert (repo / ".git" / "gate-logs" / "summary.json").is_file()
    assert not external.exists()


@pytest.mark.parametrize("status", ["stop", "running", "pending"])
def test_an_ok_state_with_a_step_that_judged_nothing_is_not_green(status: str) -> None:

    result = read_summary(_summary("ok", {"lint": ("pass", ""), "test": (status, "")}))
    assert not result.ok


def test_a_summary_alone_is_never_green() -> None:

    assert not read_summary(_summary("ok", {})).ok
    assert not read_summary(_summary("ok", {"lint": ("pass", "")})).ok


def test_the_gate_writes_nothing_to_our_stdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:

    repo = _repo(tmp_path / "repo")
    summary = repo / ".git" / "gate-logs" / "summary.json"
    summary.parent.mkdir()
    text = _summary("ok", {"lint": ("pass", "")})
    _gate_script(monkeypatch, f"echo GATE-CHATTER; printf '%s' '{text}' > '{summary}'")
    assert verify(repo, VerifyOptions()).ok
    assert "GATE-CHATTER" not in capfd.readouterr().out


def test_a_gate_node_honours_its_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    repo = _repo(tmp_path / "repo")
    _gate_script(monkeypatch, "sleep 30")
    began = time.monotonic()
    try:
        outcome = shell(_node(["just", "check"], kind="gate", timeout_s=3), _ctx(repo))
    except VerifyError:
        outcome = None
    assert time.monotonic() - began < 6, "the gate ran past the node's timeout_s"
    assert outcome is not None
    assert (outcome.ok, outcome.final) == (False, True), "a gate stopped at its limit ends the node for good"
    assert outcome.output.startswith("## gate timed out")


def test_a_gate_with_no_result_for_another_reason_is_still_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path / "repo")
    _gate_script(monkeypatch, "true")
    outcome = shell(_node(["just", "check"], kind="gate", timeout_s=30), _ctx(repo))
    assert (outcome.ok, outcome.final) == (False, False)
    assert outcome.output.startswith("## gate:")


def _slow_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    real = shutil.which("git")
    folder = tmp_path / "slowbin"
    folder.mkdir()
    wrapper = folder / "git"
    wrapper.write_text(
        f'#!/bin/sh\n[ -e "{folder}/slept" ] || {{ touch "{folder}/slept"; sleep {seconds}; }}\nexec {real} "$@"\n', encoding="utf-8"
    )
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


def test_the_gate_limit_covers_the_work_before_the_gate_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path / "repo")
    _gate_script(monkeypatch, "sleep 30")
    _slow_git(tmp_path, monkeypatch, 3)
    began = time.monotonic()
    with pytest.raises(VerifyError, match="ran past its 4s limit"):
        verify(repo, VerifyOptions(timeout=4))
    assert time.monotonic() - began < 6.5, "the gate got its whole limit again after the setup used part of it"


def test_a_gate_that_cannot_start_inside_its_limit_is_not_started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path / "repo")
    marker = tmp_path / "started"
    _gate_script(monkeypatch, f"touch '{marker}'")
    _slow_git(tmp_path, monkeypatch, 4)
    with pytest.raises(VerifyError, match="before it could start"):
        verify(repo, VerifyOptions(timeout=3))
    assert not marker.exists()


def test_the_gate_gets_the_same_small_environment_as_a_shell_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    repo = _repo(tmp_path / "repo")
    monkeypatch.setenv("YOSE_TEST_SECRET", "hunter2")
    seen = repo / ".git" / "gate-logs" / "seen"
    _gate_script(monkeypatch, f"printf '%s' \"$YOSE_TEST_SECRET\" > '{seen}'")
    with pytest.raises(VerifyError):
        verify(repo, VerifyOptions())
    assert seen.read_text(encoding="utf-8") == ""


def _ran_fine(*_a: object, **_k: object) -> tuple[int, str]:
    return 0, ""


@pytest.mark.parametrize("argv", [["just", "check"], ["uv", "run", "just", "check"]])
def test_a_node_of_kind_gate_is_run_as_the_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:

    called = []

    def fake(repo: Path, _options: VerifyOptions) -> GateResult:
        called.append(repo)
        return GateResult("r", "ok", 1, read_summary(_summary("ok", {"lint": ("pass", "")})).steps, 0)

    monkeypatch.setattr(prior, "verify", fake)
    assert shell(_node(argv, kind="gate"), _ctx(tmp_path)).ok
    assert called == [tmp_path]


@pytest.mark.parametrize("code", [0, 1, None])
@pytest.mark.parametrize(
    "argv",
    [["just", "check-all"], ["env", "uv", "run", "just", "check"], ["uv", "run", "pytest"], ["bash", "-c", "just check"]],
)
def test_other_gate_commands_are_labelled_plain_steps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int | None, argv: list[str]
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("plain step called verify")

    monkeypatch.setattr(prior, "verify", forbidden)
    raw = "x" * 5000 + "\n--- receipts ---\nreceipt\tbase\tabcdef123\npass"

    def ran(*_args: object, **_kwargs: object) -> tuple[int | None, str]:
        return code, raw

    monkeypatch.setattr(executors.repo_box, "run", ran)
    node = _node(argv, kind="gate")
    outcome = shell(node, _ctx(tmp_path))
    assert outcome.ok == (code == 0)
    assert "plain step without a base comparison" in outcome.output
    assert len(outcome.output) <= 4000
    if code is not None:
        assert flow.result_of(outcome.output) == "pass"
        plan = compile_plan(
            load(
                "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n"
                "  - id: n\n    kind: gate\n    exec: shell\n    argv: [just, check-all]\n"
            )
        )
        assert flow.receipts(plan, {"n": outcome.output}) == {"base": "abcdef123"}
    assert "plain step" not in shell(_node(argv), _ctx(tmp_path)).output


def test_the_failure_report_is_bounded_in_characters(tmp_path: Path) -> None:

    log = tmp_path / "test.log"
    log.write_text("x" * 2_000_000 + "\nAssertionError: the real failure\n", encoding="utf-8")
    report = failure_report(read_summary(_summary("FAIL (exit 1)", {"test": ("FAIL", str(log))})))
    assert "AssertionError: the real failure" in report
    assert len(report) < 50_000


def test_capped_feedback_names_every_failed_step(tmp_path: Path) -> None:

    steps = {}
    for name in ("typecheck", "test"):
        log = tmp_path / f"{name}.log"
        log.write_text("\n".join(f"{name} error {i}: " + "detail " * 20 for i in range(40)), encoding="utf-8")
        steps[name] = ("FAIL", str(log))
    report = failure_report(read_summary(_summary("FAIL (exit 1)", steps)))
    node = _node(["just", "check"], kind="gate", retry="    retry: {max: 2, goto: first}\n")
    feedback = runner_module.failure_feedback(node, report)
    assert "typecheck" in feedback
    assert "test" in feedback


def test_a_relative_log_path_is_read_from_the_repo_not_the_process_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    repo = _repo(tmp_path / "repo")
    gate_dir = repo / ".git" / "gate-logs"
    gate_dir.mkdir()
    (gate_dir / "test.log").write_text("E   assert 1 == 2\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        (gate_dir / "summary.json").write_text(_summary("FAIL (exit 1)", {"test": ("FAIL", ".git/gate-logs/test.log")}), encoding="utf-8")
        return 1

    assert "assert 1 == 2" in failure_report(verify(repo, VerifyOptions(spawn=spawn)))


def test_output_that_is_not_utf8_does_not_crash_the_shell_executor(tmp_path: Path) -> None:

    outcome = shell(_node(["bash", "-c", "printf 'caf\\351 ok'"]), _ctx(tmp_path))
    assert outcome.ok
    assert "ok" in outcome.output


def test_a_shell_node_over_its_timeout_is_a_failed_node(tmp_path: Path) -> None:

    try:
        outcome = shell(_node(["bash", "-c", "echo started; sleep 20"], timeout_s=4), _ctx(tmp_path))
    except subprocess.TimeoutExpired as err:
        pytest.fail(f"the executor raised instead of returning a failed Outcome: {err}")
    assert not outcome.ok
    assert "started" in outcome.output


def test_a_timeout_stops_the_whole_process_tree(tmp_path: Path) -> None:

    with contextlib.suppress(subprocess.TimeoutExpired):
        shell(_node(["bash", "-c", "(sleep 2; touch survived) & wait"], timeout_s=1), _ctx(tmp_path))
    time.sleep(2.5)
    assert not (tmp_path / "survived").exists(), "a grandchild outlived the node's timeout and wrote into the slot"


def test_a_command_that_is_not_installed_is_a_failed_node(tmp_path: Path) -> None:

    try:
        outcome = shell(_node(["no-such-tool-yose", "--version"]), _ctx(tmp_path))
    except FileNotFoundError as err:
        pytest.fail(f"the executor raised instead of returning a failed Outcome: {err}")
    assert not outcome.ok
    assert "no-such-tool-yose" in outcome.output


def test_a_task_placeholder_inside_a_bash_script_cannot_run_commands(tmp_path: Path) -> None:

    outcome = shell(_node(["bash", "-c", "echo {task} || true"]), _ctx(tmp_path, task="x; touch pwned"))
    assert not outcome.ok
    assert 'echo "$1"' in outcome.output
    assert not (tmp_path / "pwned").exists()


@pytest.mark.parametrize(
    "argv",
    [
        [_TASK_PLACEHOLDER],
        ["echo", "prefix{task}"],
        ["echo", "{task}{task}"],
        ["echo", "--flag={task}/suffix"],
        *[["bash", flag, _TASK_PLACEHOLDER] for flag in ("-c", "-lc", "-ec", "-xec", "--command")],
        *[["python", flag, _TASK_PLACEHOLDER] for flag in ("-c", "-e", "--eval")],
        ["node", "--eval={task}"],
        ["node", "--print={task}"],
        ["php", "-r", _TASK_PLACEHOLDER],
        ["perl", "-E", _TASK_PLACEHOLDER],
        ["node", "-p", _TASK_PLACEHOLDER],
        ["pwsh", "-COMMAND", _TASK_PLACEHOLDER],
        ["bash", "--command={task}"],
    ],
)
def test_unsafe_task_arguments_fail_before_launch(argv: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse_launch(*_args: object, **_kwargs: object) -> None:
        pytest.fail("unsafe task reached the process box")

    monkeypatch.setattr(executors.repo_box, "run", refuse_launch)
    outcome = shell(_node(argv), _ctx(tmp_path, task="$(touch pwned)"))
    assert not outcome.ok
    assert '[bash, -c, \'echo "$1"\', _, "{task}"]' in outcome.output


@pytest.mark.parametrize(
    "argv",
    [
        ["echo", _TASK_PLACEHOLDER],
        ["tool", "--flag={task}"],
        ["bash", "-c", 'echo "$1"', "_", _TASK_PLACEHOLDER],
        ["bash", "{home}/checks/source.sh", _RUN_PLACEHOLDER, _TASK_PLACEHOLDER],
    ],
)
def test_task_data_arguments_are_filled_once(argv: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    task = "x; $(touch pwned) {run}"
    seen = []

    def run(args: tuple[str, ...], *_args: object, **_kwargs: object) -> tuple[int, str]:
        seen.append(args)
        return 0, "ok"

    monkeypatch.setattr(executors.repo_box, "run", run)
    assert shell(_node(argv), _ctx(tmp_path, task=task)).ok
    assert seen == [
        tuple(
            a.replace(_TASK_PLACEHOLDER, task).replace(_HOME_PLACEHOLDER, str(tmp_path))
            if _TASK_PLACEHOLDER in a
            else a.replace(_HOME_PLACEHOLDER, str(tmp_path)).replace(_RUN_PLACEHOLDER, "r1")
            for a in argv
        )
    ]


def test_a_gate_whose_every_step_was_skipped_is_not_green() -> None:

    result = read_summary(_summary("ok", {"lint": ("skipped", ""), "test": ("skipped", "")}))
    assert not GateResult(result.run, result.state, result.seconds, result.steps, exit_code=0).ok
    mixed = read_summary(_summary("ok", {"lint": ("skipped", ""), "test": ("pass", "")}))
    assert GateResult(mixed.run, mixed.state, mixed.seconds, mixed.steps, exit_code=0).ok


def test_the_safe_shell_form_preserves_task_text_as_data(tmp_path: Path) -> None:
    task = 'x; touch pwned; $(touch pwned) "quoted"\n{run}'
    outcome = shell(_node(["bash", "-c", 'printf "%s" "$1"', "_", _TASK_PLACEHOLDER]), _ctx(tmp_path, task=task))
    assert outcome.ok
    assert outcome.output == task
    assert not (tmp_path / "pwned").exists()


def test_the_shipped_shape_source_passes_the_task_as_a_whole_argument(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Path(__file__).resolve().parents[1] / "workflows"
    plan = compile_plan(load((home / "shape.yaml").read_text(encoding="utf-8")))
    node = next(step.node for step in plan.steps if step.node.id == "source")
    task = "x; $(touch pwned) {run}"
    seen: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], *_args: object, **_kwargs: object) -> tuple[int, str]:
        seen.append(argv)
        return 0, "stored"

    monkeypatch.setattr(executors.repo_box, "run", run)
    assert shell(node, Context(task, tmp_path, {}, "", 1, "r1", home=home)).ok
    assert seen == [("bash", str(home / "checks/source.sh"), "r1", task)]


@pytest.mark.parametrize("argv", [["bash", "{home}/checks/source.sh"], ["sh", "{home}/checks/test.sh"], ["{home}/checks/test.sh"]])
@pytest.mark.parametrize("workflow_home", [False, True])
def test_workflow_check_scripts_have_no_plain_gate_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], *, workflow_home: bool
) -> None:
    monkeypatch.setattr(executors.repo_box, "run", _ran_fine)
    ctx = _ctx(tmp_path)
    if workflow_home:
        ctx = dataclasses.replace(ctx, home=tmp_path / "workflow")
    outcome = shell(_node(argv, kind="gate"), ctx)
    assert outcome.ok
    assert outcome.output == ""
