"""The behaviour every agent adapter must show, asserted once and run against each CLI's fake.

A case an adapter cannot pass because any-agent lacks something is a strict xfail in ``GAPS``, named by its reason: when shelf
closes the gap the xfail turns red and is deleted. No assertion is loosened for one agent.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypedDict, Unpack

import pytest
from any_agent import events as ev

from yosefactory.adapters import ADAPTERS, AgentReport, Launch, Place, _verdict, adapter

if TYPE_CHECKING:
    from collections.abc import Callable

FAKES = Path(__file__).parent / "fakes"
KINDS = tuple(ADAPTERS)
SECRETS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "OPENROUTER_API_KEY")
ALLOWED = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK")
OWN = {
    "claude": ("CLAUDE_", "LC_"),
    "codex": ("CODEX_", "LC_"),
    "opencode": ("OPENCODE_", "XDG_", "SHELL", "LC_", "MISE_", "UV_CACHE"),
    "pi": ("PI_", "LC_"),
}
PIN = "the pinned any-agent 0.40.0 has no ContextUsage (0.42.0 has): "
# A signal the CLI gives and any-agent drops: strict, so the day shelf closes the gap the test turns red and the entry is deleted.
GAPS: dict[tuple[str, str], str] = {
    ("context", "codex"): PIN + "Codex context is the rollout's last_token_usage.input_tokens",
    ("window", "claude"): PIN + "Claude's modelUsage.contextWindow is not kept",
    ("window", "codex"): PIN + "the rollout's info.model_context_window is not kept",
    ("window", "pi"): "pi.py: the window is on Pi's model object (RPC get_state, --list-models); no probe reads it (pi.md G3)",
    ("compactions", "claude"): PIN + "system/compact_boundary is not counted",
    ("compactions", "codex"): PIN + "the rollout's compacted line is not counted",
    ("compactions", "pi"): "pi.py: compaction_start/compaction_end become Unknown, so nothing is counted (pi.md G2)",
    ("resets", "codex"): "quota.py: rate_limit() looks for a window named like rate_limit_reached_type, so no reset time (codex.md G7)",
    ("spendcap", "codex"): "vendors/openai.py: the spend-cap messages of protocol/src/error.rs are no credit words (codex.md G9)",
    ("login", "pi"): "vendors: Pi's own 'No API key found for <provider>.' is no login word; it classifies as worker_failed",
    ("refusal", "opencode"): "opencode.py: ContentFilterError / step_finish reason content-filter is not told apart (opencode.md G16)",
    ("refusal", "pi"): "pi.py: rawStopReason is dropped, so a refusal is a plain error (pi.md G7)",
}
# The CLI itself says nothing a harness could read: nothing to fix in any-agent, the factory has to live with it.
SILENT: dict[tuple[str, str], str] = {
    ("window", "opencode"): "run --format json carries no context window (it is in the models.dev catalog and the V2 HTTP API)",
    ("compactions", "opencode"): "run --format json carries no compaction event (only the server's event bus does)",
    ("exhausted", "opencode"): "OpenCode reports no quota window for a provider key; a limit is only the provider's error text",
    ("exhausted", "pi"): "Pi reports no quota at all; a limit is only the provider's error text",
    ("resets", "opencode"): "OpenCode reports no quota window, so no reset time",
    ("resets", "pi"): "Pi reports no quota window, so no reset time",
    ("refusal", "codex"): "a model that declines answers in prose: exit 0, a normal agent_message, no marker",
    ("denied", "pi"): "Pi has no permission checks: nothing can refuse a call",
    ("budget", "codex"): "Codex has no spend cap of its own and reports no cost",
    ("budget", "opencode"): "OpenCode has no spend cap flag",
    ("budget", "pi"): "Pi has no spend cap flag",
    ("spendcap", "claude"): "only Codex has workspace spend-cap wordings",
    ("spendcap", "opencode"): "only Codex has workspace spend-cap wordings",
    ("spendcap", "pi"): "only Codex has workspace spend-cap wordings",
}


class Seen:
    """What the fake CLI recorded about its launch, and the events any-agent parsed from its stream."""

    def __init__(self, bin_dir: Path) -> None:
        self.bin = bin_dir
        self.events: list[ev.HarnessEvent] = []

    def started(self, pid: int) -> None:
        pass

    def feed(self, e: ev.HarnessEvent) -> None:
        self.events.append(e)

    def poll(self, idle_s: float) -> None:
        pass

    def end(self, status: object, cost_usd: float | None = None) -> None:
        pass

    @property
    def call(self) -> dict[str, object]:
        data: dict[str, object] = json.loads((self.bin / "seen.json").read_text(encoding="utf-8"))
        return data

    @property
    def argv(self) -> list[str]:
        argv = self.call["argv"]
        assert isinstance(argv, list)
        return [str(a) for a in argv]

    def pids(self) -> list[int]:
        return [int(p) for p in (self.bin / "pids").read_text(encoding="utf-8").split()]


class Changes(TypedDict, total=False):
    """What a test changes about the launch."""

    timeout_s: float
    place: Place
    resume: str
    budget_usd: float
    stop: Callable[[], bool]


class Run(Protocol):
    def __call__(self, scenario: str, **changes: Unpack[Changes]) -> tuple[AgentReport, Seen]: ...


@pytest.fixture(params=KINDS)
def kind(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def gap(kind: str, request: pytest.FixtureRequest) -> Callable[[str], None]:
    """``gap("refusal")``: skip when this CLI gives no signal for the case; expect a failure while any-agent drops the signal."""

    def mark(case: str) -> None:
        silent = SILENT.get((case, kind))
        if silent:
            pytest.skip(f"CLI gives no signal: {silent}")
        reason = GAPS.get((case, kind))
        if reason:
            request.applymarker(pytest.mark.xfail(reason=reason, strict=True))

    return mark


@pytest.fixture
def play(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Run:
    bin_dir, slot, home = tmp_path / "bin", tmp_path / "slot", tmp_path / "home"
    for folder in (bin_dir, slot, home):
        folder.mkdir()
    exe = bin_dir / kind
    lines = ("import sys", f"sys.path.insert(0, {str(FAKES)!r})", "from cli import play", f"from {kind} import BEFORE, SCENARIOS, VERSION")
    script = f"#!{sys.executable}\n" + "\n".join((*lines, "play(SCENARIOS, VERSION, BEFORE)")) + "\n"
    exe.write_text(script, encoding="utf-8")
    exe.chmod(0o755)
    environ = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(tmp_path), **dict.fromkeys(SECRETS, "s3cret")}

    def run(scenario: str, **changes: Unpack[Changes]) -> tuple[AgentReport, Seen]:
        (bin_dir / "scenario").write_text(scenario, encoding="utf-8")
        seen = Seen(bin_dir)
        launch = Launch(
            cwd=slot,
            prompt="do the task",
            timeout_s=changes.get("timeout_s", 60.0),
            place=changes.get("place"),
            resume=changes.get("resume"),
            budget_usd=changes.get("budget_usd"),
            stop=changes.get("stop"),
            live=seen,
        )
        return adapter(kind).start(launch, environ), seen

    return run


def _alive(pid: int) -> bool:
    stat = Path(f"/proc/{pid}/stat")
    try:
        return stat.read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def _gone(pids: list[int]) -> bool:
    end = time.monotonic() + 10
    while time.monotonic() < end and any(_alive(p) for p in pids):
        time.sleep(0.05)
    return not any(_alive(p) for p in pids)


# ---- starting --------------------------------------------------------------------------------------------------------------------------
def test_it_starts_headless_in_the_slot_with_the_prompt_on_stdin(play: Run, tmp_path: Path) -> None:
    report, seen = play("answer")
    assert report.ok
    assert seen.call["cwd"] == str((tmp_path / "slot").resolve())
    assert str(seen.call["stdin"]).startswith("do the task")


def _opencode_may_edit(seen: Seen) -> bool:
    env = seen.call["env"]
    assert isinstance(env, dict)
    permission = json.loads(env["OPENCODE_CONFIG_CONTENT"])["permission"]
    return bool(permission["*"] == "allow" and permission.get("edit") != "deny")


WRITE: dict[str, Callable[[Seen], bool]] = {
    "claude": lambda s: "auto" in s.argv and "Edit,Write" in s.argv[s.argv.index("--tools") + 1],
    "codex": lambda s: s.argv[s.argv.index("-s") + 1] == "workspace-write" and 'approval_policy="never"' in s.argv,
    "opencode": _opencode_may_edit,
    "pi": lambda s: "write" in s.argv[s.argv.index("--tools") + 1] and "--no-approve" in s.argv,
}


def test_the_default_place_asks_for_write_access_and_never_waits_for_a_person(play: Run, kind: str) -> None:
    _, seen = play("answer")
    assert WRITE[kind](seen), seen.argv


def test_a_place_the_cli_cannot_run_in_is_refused_before_anything_starts(play: Run, kind: str) -> None:
    places: tuple[Place, ...] = ("direct", "sandbox")
    missing = [p for p in places if p not in adapter(kind).places]
    if not missing:
        pytest.skip(f"{kind} runs direct and sandboxed")
    with pytest.raises(ValueError, match="cannot run"):
        play("answer", place=missing[0])


def test_codex_direct_means_no_sandbox_and_no_approval_prompts(play: Run, kind: str) -> None:
    if kind != "codex":
        pytest.skip("only Codex needs its sandbox named off to run direct")
    _, seen = play("answer", place="direct")
    assert seen.argv[seen.argv.index("-s") + 1] == "danger-full-access"
    assert 'approval_policy="never"' in seen.argv


# macOS itself adds this one to every process it starts (the text encoding CoreFoundation should assume); it is not passed
# on by the factory and holds no secret. Named exactly, on macOS only: nothing wider is let through.
_SYSTEM = ("__CF_USER_TEXT_ENCODING",) if sys.platform == "darwin" else ()


def test_the_worker_gets_no_secret_beyond_the_allow_list(play: Run, kind: str) -> None:
    _, seen = play("answer")
    env = seen.call["env"]
    assert isinstance(env, dict)
    assert not [name for name in SECRETS if name in env]
    known = {*ALLOWED, *adapter(kind).keep, *_SYSTEM}
    extra = sorted(name for name in env if name not in known and not name.startswith(OWN[kind]))
    assert not extra, extra  # beyond the allow-list only what the CLI's own launch sets for itself


RESUME: dict[str, Callable[[list[str]], bool]] = {
    "claude": lambda a: a[a.index("--resume") + 1] == "ref-9",
    "codex": lambda a: a[:2] == ["exec", "resume"] and a[-2:] == ["ref-9", "-"],
    "opencode": lambda a: a[a.index("--session") + 1] == "ref-9",
    "pi": lambda a: a[a.index("--session") + 1] == "ref-9",
}


def test_resume_passes_the_earlier_session_in_the_clis_own_form(play: Run, kind: str) -> None:
    _, seen = play("answer", resume="ref-9")
    assert RESUME[kind](seen.argv), seen.argv


# ---- a run that finishes ---------------------------------------------------------------------------------------------------------------
def test_an_answer_is_ok_with_its_text_and_a_session_to_resume(play: Run, kind: str) -> None:
    report, _ = play("answer")
    assert (report.state, report.verdict, report.text, report.kind) == ("done", "ok", "all done", kind)
    assert report.ref


def test_a_command_and_a_tool_call_are_seen_as_events(play: Run) -> None:
    _, seen = play("answer")
    assert any(isinstance(e, ev.Cmd | ev.CmdEnd) and e.text == "ls" for e in seen.events)
    assert any(isinstance(e, ev.Tool | ev.ToolEnd) and "x.py" in (*e.paths, e.arg) for e in seen.events)


def test_tokens_are_reported(play: Run) -> None:
    report, _ = play("answer")
    assert report.usage.input and report.usage.output
    assert report.usage.incomplete is not True


COST = {"claude": 0.25, "codex": None, "opencode": 0.03, "pi": 0.003}


def test_cost_is_the_clis_own_figure_or_none(play: Run, kind: str) -> None:
    report, _ = play("answer")
    assert report.cost_usd == pytest.approx(COST[kind])


def test_a_run_that_reports_no_cost_has_none_never_zero(play: Run) -> None:
    report, _ = play("nocost")
    assert report.ok
    assert report.cost_usd is None


def test_context_tokens_are_reported(play: Run, gap: Callable[[str], None]) -> None:
    gap("context")
    report, _ = play("answer")
    assert report.context.tokens


def test_the_context_window_is_reported(play: Run, gap: Callable[[str], None]) -> None:
    gap("window")
    report, _ = play("answer")
    assert report.context.window_tokens


def test_compactions_are_counted(play: Run, gap: Callable[[str], None]) -> None:
    gap("compactions")
    report, _ = play("answer")
    assert report.context.compactions is not None


# ---- a run that does not finish, each way told apart -----------------------------------------------------------------------------------
def test_a_limit_is_not_a_plain_failure(play: Run) -> None:
    report, _ = play("limit")
    assert (report.state, report.verdict) == ("failed", "limit")


def test_a_spent_quota_window_is_proven(play: Run, gap: Callable[[str], None]) -> None:
    gap("exhausted")
    report, _ = play("limit")
    assert report.exhausted


def test_a_spent_quota_window_says_when_it_resets(play: Run, gap: Callable[[str], None]) -> None:
    gap("resets")
    report, _ = play("limit")
    assert report.resets_at == 1798380000


def test_spent_credit_is_told_apart_from_a_limit(play: Run, gap: Callable[[str], None]) -> None:
    gap("credit")
    report, _ = play("credit")
    assert (report.state, report.verdict) == ("failed", "credit")


def test_a_spend_cap_set_by_the_workspace_is_credit_too(play: Run, gap: Callable[[str], None]) -> None:
    gap("spendcap")
    report, _ = play("spendcap")
    assert (report.state, report.verdict) == ("failed", "credit")


def test_the_budget_cap_we_set_is_told_apart_and_its_cost_is_kept(play: Run, gap: Callable[[str], None]) -> None:
    gap("budget")
    report, _ = play("budget", budget_usd=0.5)
    assert (report.state, report.verdict) == ("failed", "budget")
    assert report.cost_usd == pytest.approx(0.51)
    assert "budget" in report.detail.lower()


def test_not_logged_in_is_told_apart(play: Run, gap: Callable[[str], None]) -> None:
    gap("login")
    report, _ = play("login")
    assert (report.state, report.verdict) == ("failed", "login")


def test_a_model_refusal_is_not_an_answer_and_not_a_crash(play: Run, gap: Callable[[str], None]) -> None:
    gap("refusal")
    report, _ = play("refusal")
    assert report.verdict == "refused"
    assert not report.ok


def test_a_refused_tool_call_is_listed_even_when_the_run_finishes(play: Run, gap: Callable[[str], None]) -> None:
    gap("denied")
    report, _ = play("denied")
    assert report.ok
    assert any("git push" in d or "Bash" in d or "bash" in d for d in report.denials), report.denials


def test_a_model_call_that_failed_is_not_ok_even_when_the_cli_exits_zero(play: Run) -> None:
    report, _ = play("softfail")
    assert not report.ok
    assert report.state == "failed"
    assert report.detail or report.text


def test_a_cli_that_dies_is_a_failure_with_its_last_words(play: Run) -> None:
    report, _ = play("crash")
    assert (report.state, report.verdict) == ("failed", "failed")
    assert "boom" in report.detail
    assert report.cost_usd is None


def test_a_hang_is_stopped_by_the_timeout_and_its_whole_tree_is_gone(play: Run) -> None:
    report, seen = play("hang", timeout_s=1.0)
    assert (report.state, report.verdict) == ("failed", "timeout")
    assert _gone(seen.pids())


def test_a_stop_we_ask_for_ends_the_run_as_stopped_and_its_tree_is_gone(play: Run) -> None:
    report, seen = play("stop", stop=lambda: True)
    assert (report.state, report.verdict) == ("stopped", "stopped")
    assert _gone(seen.pids())


def test_a_stop_asked_in_the_middle_of_a_run_ends_it_too(play: Run, tmp_path: Path) -> None:
    pids = tmp_path / "bin" / "pids"  # the fake writes it once its first event is out: only then do we ask
    began = time.monotonic()
    report, seen = play("stop", stop=pids.exists)
    assert (report.state, report.verdict) == ("stopped", "stopped")
    assert _gone(seen.pids())
    assert time.monotonic() - began < 30


# ---- what a review of the first version found ---------------------------------------------------------------------------------
def test_a_refused_call_does_not_explain_a_later_failure() -> None:
    assert _verdict("failed", "worker_failed", "none", refused=False) == "failed"


def test_a_timeout_with_a_spent_window_on_record_is_still_a_timeout() -> None:
    assert _verdict("failed", "timeout", "window_exhausted", refused=False) == "timeout"
    assert _verdict("failed", "logged_out", "window_exhausted", refused=False) == "login"
    assert _verdict("failed", "worker_failed", "window_exhausted", refused=False) == "limit"


def test_claude_does_not_run_direct_when_a_sandbox_was_asked_without_settings(play: Run, kind: str) -> None:
    if kind != "claude":
        pytest.skip("only Claude takes its sandbox as settings")
    with pytest.raises(ValueError, match="without settings"):
        play("answer", place="sandbox")
