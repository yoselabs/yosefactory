"""Assessment of the gate and the shell executor: each test states what SHOULD hold and fails on the code as merged."""

from __future__ import annotations

import contextlib
import dataclasses
import json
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
from yosefactory.verify import GateResult, VerifyError, failure_report, read_summary, verify

if TYPE_CHECKING:
    from any_workflow import Node

_GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@t")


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
    """Make the gate command a shell script, so the real ``_spawn`` runs it."""
    monkeypatch.setattr(verify_module, "GATE", ("sh", "-c", script))


# --- a red gate the next attempt cannot act on -------------------------------------------------------------------------------


@pytest.mark.parametrize("ending", ["interrupted", "busy", "killed"])
def test_a_red_gate_with_no_failed_step_still_reports_why(tmp_path: Path, ending: str) -> None:
    """gate-runner ends `interrupted`, `busy` or (killed) `running` with no FAIL step: the report must not be empty."""
    folder, root = tmp_path / "logs", tmp_path / "root"
    folder.mkdir()
    root.mkdir()
    run = RunLog(folder, root, "r1", tmp_path, ["just", "check"], "just check")
    if ending != "busy":  # a busy gate never plans a step
        run.plan(["lint", "test"], {}, {})
        run.mark("lint", "pass", 1)
        run.mark("test", "running")
    if ending != "killed":  # SIGKILL or OOM: the last summary written says `running`
        run.finish(ending)
    result = read_summary((folder / "summary.json").read_text(encoding="utf-8"))
    assert not result.ok
    assert failure_report(result).strip(), f"a gate that ended {result.state!r} gives the retried node no feedback at all"


def test_a_failed_gate_node_never_has_an_empty_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Outcome(ok=False, output="") drops the 'previous attempt failed' section of the next prompt and reads as 'same failure'."""
    repo = _repo(tmp_path / "repo")
    summary = repo / ".git" / "gate-logs" / "summary.json"
    summary.parent.mkdir()
    text = _summary("FAIL (exit 1)", {"lint": ("pass", ""), "test": ("stop", "")})  # --fail-fast / GATE_FAIL_FAST: not judged
    _gate_script(monkeypatch, f"printf '%s' '{text}' > '{summary}'; exit 1")
    outcome = shell(_node(["just", "check"], kind="gate"), _ctx(repo))
    assert not outcome.ok
    assert outcome.output.strip()


def test_a_gate_that_fails_before_its_steps_is_a_failed_node_not_a_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`just check` runs gate-start and beads-lint before `steps`: a failure there leaves no summary and must fail the node, not raise."""
    repo = _repo(tmp_path / "repo")
    _gate_script(monkeypatch, "echo 'beads-lint: bd is not installed -- run just tools' >&2; exit 2")
    try:
        outcome = shell(_node(["just", "check"], kind="gate"), _ctx(repo))
    except VerifyError as err:
        pytest.fail(f"the executor raised instead of returning a failed Outcome: {err}")
    assert outcome == Outcome(ok=False, output=outcome.output)
    assert "exit 2" in outcome.output or "bd is not installed" in outcome.output


def test_a_gate_that_changes_a_tracked_file_is_a_failed_node_not_a_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A repo gate that formats or regenerates a tracked file must come back as feedback, not as a traceback that ends the run."""
    repo = _repo(tmp_path / "repo")
    _gate_script(monkeypatch, "echo 2 > a.txt; exit 0")
    try:
        outcome = shell(_node(["just", "check"], kind="gate"), _ctx(repo))
    except VerifyError as err:
        pytest.fail(f"the executor raised instead of returning a failed Outcome: {err}")
    assert not outcome.ok
    assert "a.txt" in outcome.output  # the next attempt needs to know which file moved


# --- green or red for something that was not this gate, on this tree --------------------------------------------------------------


def test_an_untracked_file_that_changes_under_the_gate_is_noticed(tmp_path: Path) -> None:
    """New source files an agent added are untracked: `git diff HEAD` does not see them, so the snapshot must."""
    repo = _repo(tmp_path / "repo")
    gate_dir = repo / ".git" / "gate-logs"
    gate_dir.mkdir()
    (repo / "new_module.py").write_text("x = 1\n", encoding="utf-8")  # untracked, as an agent leaves it

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        (repo / "new_module.py").write_text("x = 'changed while the gate ran'\n", encoding="utf-8")
        (gate_dir / "summary.json").write_text(_summary("ok", {"lint": ("pass", "")}), encoding="utf-8")
        return 0

    with pytest.raises(VerifyError, match="tree changed"):
        verify(repo, spawn=spawn)


def test_a_summary_of_a_run_that_started_before_this_gate_is_not_read_as_its_result(tmp_path: Path) -> None:
    """A newly written summary from an earlier run cannot supply this gate's verdict."""
    repo = _repo(tmp_path / "repo")
    gate_dir = repo / ".git" / "gate-logs"
    gate_dir.mkdir()
    old = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(time.time() - 3600))

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        # our gate died before `steps` (exit 2, no summary of its own); a gate started an hour ago finishes meanwhile
        (gate_dir / "summary.json").write_text(_summary("FAIL (exit 1)", {"test": ("FAIL", "")}, started=old), encoding="utf-8")
        return 2

    with pytest.raises(VerifyError, match="started before"):
        verify(repo, spawn=spawn)


@pytest.mark.parametrize("offset, accepted", [(0, True), (-1, False), (1, True)])
def test_summary_start_allows_only_whole_second_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offset: int, accepted: bool
) -> None:
    repo = _repo(tmp_path / "repo")
    summary = repo / ".git" / "gate-logs" / "summary.json"
    summary.parent.mkdir()
    now = 1_800_000_000.9
    monkeypatch.setattr(time, "time", lambda: now)
    started = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.gmtime(int(now) + offset))

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        summary.write_text(_summary("ok", {"lint": ("pass", "")}, started=started), encoding="utf-8")
        return 0

    if accepted:
        assert verify(repo, spawn=spawn).ok
    else:
        with pytest.raises(VerifyError, match="started before"):
            verify(repo, spawn=spawn)


def test_the_gate_result_is_found_where_gate_runner_writes_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real gate's allowlisted environment drops GATE_LOG_ROOT; both sides use the worktree's git folder."""
    repo = _repo(tmp_path / "repo")
    external = tmp_path / "shared-logs"
    monkeypatch.setenv("GATE_LOG_ROOT", str(external))
    seen = []

    def run(_argv: tuple[str, ...], cwd: Path, *, env: dict[str, str], **_kwargs: object) -> tuple[int, str]:
        assert "GATE_LOG_ROOT" not in env
        seen.append(cwd)
        run = open_run(cwd, env, argv=["just", "check"], runner="just")
        assert run is not None
        run.plan(["lint"], {}, {})
        run.mark("lint", "pass", 1)
        run.finish("ok")
        return 0, ""

    monkeypatch.setattr(verify_module.repo_box, "run", run)
    assert verify(repo).ok
    assert seen == [repo]
    assert (repo / ".git" / "gate-logs" / "summary.json").is_file()
    assert not external.exists()


@pytest.mark.parametrize("status", ["stop", "running", "pending"])
def test_an_ok_state_with_a_step_that_judged_nothing_is_not_green(status: str) -> None:
    """Only `fail` is read as not-green; gate-runner also writes stop, running and pending, none of which is a pass."""
    result = read_summary(_summary("ok", {"lint": ("pass", ""), "test": (status, "")}))
    assert not result.ok


def test_a_summary_alone_is_never_green() -> None:
    """exit_code None counts as exit 0, and a summary with no steps counts as verified."""
    assert not read_summary(_summary("ok", {})).ok
    assert not read_summary(_summary("ok", {"lint": ("pass", "")})).ok  # nobody saw the exit code: check-extra is unknown


# --- the gate process itself -------------------------------------------------------------------------------------------------


def test_the_gate_writes_nothing_to_our_stdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]) -> None:
    """stdout is the MCP server's JSON-RPC stream and the CLI's JSON result: the gate's own output must not go there."""
    repo = _repo(tmp_path / "repo")
    summary = repo / ".git" / "gate-logs" / "summary.json"
    summary.parent.mkdir()
    text = _summary("ok", {"lint": ("pass", "")})
    _gate_script(monkeypatch, f"echo GATE-CHATTER; printf '%s' '{text}' > '{summary}'")
    assert verify(repo).ok
    assert "GATE-CHATTER" not in capfd.readouterr().out


def test_a_gate_node_honours_its_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """node.timeout_s is ignored for a gate: a gate queued behind another (no `--wait`) holds the run and the slot for good."""
    repo = _repo(tmp_path / "repo")
    _gate_script(monkeypatch, "sleep 4")
    began = time.monotonic()
    try:
        outcome = shell(_node(["just", "check"], kind="gate", timeout_s=1), _ctx(repo))
    except VerifyError:
        outcome = None
    assert time.monotonic() - began < 3, "the gate ran past the node's timeout_s"
    assert outcome is not None
    assert not outcome.ok


def test_the_gate_gets_the_same_small_environment_as_a_shell_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A shell node and the agent get an allowlisted environment; the gate (repo-controlled recipes) inherits every secret."""
    repo = _repo(tmp_path / "repo")
    monkeypatch.setenv("YOSE_TEST_SECRET", "hunter2")
    seen = repo / ".git" / "gate-logs" / "seen"  # a gate writes nothing outside its checkout and gate folders
    _gate_script(monkeypatch, f"printf '%s' \"$YOSE_TEST_SECRET\" > '{seen}'")
    with pytest.raises(VerifyError):
        verify(repo)
    assert seen.read_text(encoding="utf-8") == ""


def _ran_fine(*_a: object, **_k: object) -> tuple[int, str]:
    return 0, ""


@pytest.mark.parametrize("argv", [["just", "check"], ["uv", "run", "just", "check"]])
def test_a_node_of_kind_gate_is_run_as_the_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:
    """Both spellings of the gate go to the factory's gate, which runs `verify.GATE` on the slot and on the base commit."""
    called = []

    def fake(repo: Path, **_kwargs: object) -> GateResult:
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


# --- the failure report ------------------------------------------------------------------------------------------------------


def test_the_failure_report_is_bounded_in_characters(tmp_path: Path) -> None:
    """40 lines but no character bound: one long line (minified output, a data dump) goes whole into the journal and the prompt."""
    log = tmp_path / "test.log"
    log.write_text("x" * 2_000_000 + "\nAssertionError: the real failure\n", encoding="utf-8")
    report = failure_report(read_summary(_summary("FAIL (exit 1)", {"test": ("FAIL", str(log))})))
    assert "AssertionError: the real failure" in report
    assert len(report) < 50_000


def test_capped_feedback_names_every_failed_step(tmp_path: Path) -> None:
    """The runner keeps the last 4000 characters of the report: with two failed steps the first one's name and log are cut away."""
    steps = {}
    for name in ("typecheck", "test"):
        log = tmp_path / f"{name}.log"
        log.write_text("\n".join(f"{name} error {i}: " + "detail " * 20 for i in range(40)), encoding="utf-8")
        steps[name] = ("FAIL", str(log))
    report = failure_report(read_summary(_summary("FAIL (exit 1)", steps)))
    node = _node(["just", "check"], kind="gate", retry="    retry: {max: 2, goto: first}\n")
    feedback = runner_module._feedback(node, report)  # the default (capped) mode
    assert "typecheck" in feedback
    assert "test" in feedback


def test_a_relative_log_path_is_read_from_the_repo_not_the_process_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The log path comes from the summary and is opened as given: relative to wherever the factory process happens to run."""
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

    assert "assert 1 == 2" in failure_report(verify(repo, spawn=spawn))


# --- the shell executor ------------------------------------------------------------------------------------------------------


def test_output_that_is_not_utf8_does_not_crash_the_shell_executor(tmp_path: Path) -> None:
    """text=True decodes strictly: one Latin-1 byte in a tool's output raises UnicodeDecodeError out of the run."""
    outcome = shell(_node(["bash", "-c", "printf 'caf\\351 ok'"]), _ctx(tmp_path))
    assert outcome.ok
    assert "ok" in outcome.output


def test_a_shell_node_over_its_timeout_is_a_failed_node(tmp_path: Path) -> None:
    """subprocess.TimeoutExpired is not caught: a slow install or push ends the whole run with a traceback and no journal entry."""
    try:
        outcome = shell(_node(["bash", "-c", "echo started; sleep 5"], timeout_s=1), _ctx(tmp_path))
    except subprocess.TimeoutExpired as err:
        pytest.fail(f"the executor raised instead of returning a failed Outcome: {err}")
    assert not outcome.ok
    assert "started" in outcome.output  # what it printed before the limit is the feedback


def test_a_timeout_stops_the_whole_process_tree(tmp_path: Path) -> None:
    """Only the direct child is killed at the timeout: what it started keeps running in the slot the next attempt works in."""
    with contextlib.suppress(subprocess.TimeoutExpired):
        shell(_node(["bash", "-c", "(sleep 2; touch survived) & wait"], timeout_s=1), _ctx(tmp_path))
    time.sleep(2.5)
    assert not (tmp_path / "survived").exists(), "a grandchild outlived the node's timeout and wrote into the slot"


def test_a_command_that_is_not_installed_is_a_failed_node(tmp_path: Path) -> None:
    """A missing executable (just, gh, bd on a new box) raises FileNotFoundError instead of failing the node with a message."""
    try:
        outcome = shell(_node(["no-such-tool-yose", "--version"]), _ctx(tmp_path))
    except FileNotFoundError as err:
        pytest.fail(f"the executor raised instead of returning a failed Outcome: {err}")
    assert not outcome.ok
    assert "no-such-tool-yose" in outcome.output


def test_a_task_placeholder_inside_a_bash_script_cannot_run_commands(tmp_path: Path) -> None:
    """{task} is pasted into `bash -c` text when a workflow writes it there: the task's content runs as shell."""
    outcome = shell(_node(["bash", "-c", "echo {task} || true"]), _ctx(tmp_path, task="x; touch pwned"))
    assert not outcome.ok
    assert 'echo "$1"' in outcome.output
    assert not (tmp_path / "pwned").exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["{task}"],
        ["echo", "prefix{task}"],
        ["echo", "{task}{task}"],
        ["echo", "--flag={task}/suffix"],
        *[["bash", flag, "{task}"] for flag in ("-c", "-lc", "-ec", "-xec", "--command")],
        *[["python", flag, "{task}"] for flag in ("-c", "-e", "--eval")],
        ["node", "--eval={task}"],
        ["node", "--print={task}"],
        ["php", "-r", "{task}"],
        ["perl", "-E", "{task}"],
        ["node", "-p", "{task}"],
        ["pwsh", "-COMMAND", "{task}"],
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
        ["echo", "{task}"],
        ["tool", "--flag={task}"],
        ["bash", "-c", 'echo "$1"', "_", "{task}"],
        ["bash", "{home}/checks/source.sh", "{run}", "{task}"],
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
            a.replace("{task}", task).replace("{home}", str(tmp_path))
            if "{task}" in a
            else a.replace("{home}", str(tmp_path)).replace("{run}", "r1")
            for a in argv
        )
    ]


def test_a_gate_whose_every_step_was_skipped_is_not_green() -> None:
    """A skipped step judged nothing: if all are skipped, no check ran and the work was never tested."""
    result = read_summary(_summary("ok", {"lint": ("skipped", ""), "test": ("skipped", "")}))
    assert not GateResult(result.run, result.state, result.seconds, result.steps, exit_code=0).ok
    mixed = read_summary(_summary("ok", {"lint": ("skipped", ""), "test": ("pass", "")}))
    assert GateResult(mixed.run, mixed.state, mixed.seconds, mixed.steps, exit_code=0).ok


def test_the_safe_shell_form_preserves_task_text_as_data(tmp_path: Path) -> None:
    task = 'x; touch pwned; $(touch pwned) "quoted"\n{run}'
    outcome = shell(_node(["bash", "-c", 'printf "%s" "$1"', "_", "{task}"]), _ctx(tmp_path, task=task))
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], workflow_home: bool
) -> None:
    monkeypatch.setattr(executors.repo_box, "run", _ran_fine)
    ctx = _ctx(tmp_path)
    if workflow_home:
        ctx = dataclasses.replace(ctx, home=tmp_path / "workflow")
    outcome = shell(_node(argv, kind="gate"), ctx)
    assert outcome.ok
    assert outcome.output == ""
