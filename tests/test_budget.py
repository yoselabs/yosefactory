from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory import agent as agent_module
from yosefactory import usage
from yosefactory.adapters import AgentReport, Launch, adapter
from yosefactory.agent import compose, routed, session_id
from yosefactory.place import env_for
from yosefactory.routing import Choice, License, Routes, check_tiers, load_routes
from yosefactory.runner import Context

if TYPE_CHECKING:
    from any_workflow import Node

from yosefactory.routing import Pick

NOW = time.time()
WORKFLOW = """\
schema: factory.workflow/2
name: w
version: 1
nodes:
  - id: implement
    kind: agent
    exec: prompt
    prompt: prompts/implement.md
    timeout_s: 60
"""
PINNED = WORKFLOW.replace("    timeout_s: 60", "    model: opus\n    timeout_s: 60")
ROUTES = Routes(licenses=(License("claude", "claude", {"high": (Choice("opus"),), "mid": (Choice("sonnet"),)}),))


def _node(text: str = WORKFLOW) -> Node:
    return compile_plan(load(text)).steps[0].node


def _ctx(tmp_path: Path, **kw: object) -> Context:
    slot = tmp_path / "slot"
    (slot / "prompts").mkdir(parents=True, exist_ok=True)
    (slot / "prompts" / "implement.md").write_text("Implement.\n", encoding="utf-8")
    base: dict[str, object] = {"task": "t", "slot": slot, "outputs": {}, "feedback": "", "attempt": 1, "run": "run-1", "home": slot}
    return Context(**(base | kw))  # type: ignore[arg-type]


def _done(cost: float | None = 0.3) -> AgentReport:
    return AgentReport(kind="claude", state="done", verdict="ok", text="ok", cost_usd=cost, ref="sess-1")


def _row(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "at": NOW - 600,
        "seconds": 5.0,
        "run": "run-1",
        "node": "implement",
        "attempt": 1,
        "license": "claude",
        "harness": "claude",
        "model": "sonnet",
        "state": "done",
        "exhaustion": "none",
        "cost_usd": 0.8,
        "session": "sess-0",
    }
    return base | kw


def test_a_budget_is_a_ceiling_for_the_whole_run_and_each_launch_gets_what_is_left(tmp_path: Path) -> None:
    ledger = tmp_path / "usage.jsonl"
    usage.append(ledger, _row())
    seen: list[float | None] = []

    def launch(_n: Node, ctx: Context, _c: Pick, _p: str, _e: dict[str, str]) -> AgentReport:
        seen.append(ctx.budget_usd)
        return _done()

    outcome = routed(ROUTES, ledger, launch=launch)(_node(), _ctx(tmp_path, budget_usd=1.0, attempt=2))
    assert outcome.ok
    assert seen == [pytest.approx(0.2)]
    again = routed(ROUTES, ledger, launch=launch)(_node(), _ctx(tmp_path, budget_usd=1.0, attempt=3))
    assert not again.ok
    assert again.final
    assert again.output.startswith("budget:")
    assert len(seen) == 1, "no launch once the ceiling is spent"


def test_a_launch_with_no_reported_cost_is_named_and_never_counted_as_zero(tmp_path: Path) -> None:
    ledger = tmp_path / "usage.jsonl"
    usage.append(ledger, _row(cost_usd=1.5))
    usage.append(ledger, _row(cost_usd=None))
    spend = usage.spent(usage.read(ledger), "run-1")
    assert (spend.usd, spend.launches, spend.unknown) == (1.5, 2, 1)
    outcome = routed(ROUTES, ledger, launch=lambda *_: _done())(_node(), _ctx(tmp_path, budget_usd=1.0))
    assert "1 launch(es) reported no cost" in outcome.output


def test_no_budget_means_no_cap_here_and_other_runs_are_not_counted(tmp_path: Path) -> None:
    ledger = tmp_path / "usage.jsonl"
    usage.append(ledger, _row(run="other", cost_usd=99.0))
    seen: list[float | None] = []
    routed(ROUTES, ledger, launch=lambda _n, c, *_: seen.append(c.budget_usd) or _done())(_node(), _ctx(tmp_path, budget_usd=5.0))
    assert seen == [5.0]


def test_a_pinned_model_waits_for_its_closed_license_instead_of_skipping_quota(tmp_path: Path) -> None:
    ledger = tmp_path / "usage.jsonl"
    reset = NOW + 3000
    usage.append(
        ledger, _row(model="opus", exhaustion="window_exhausted", window="five_hour", resets_at=reset, state="failed", at=NOW - 10)
    )
    called: list[int] = []
    outcome = routed(ROUTES, ledger, launch=lambda *_: called.append(1) or _done())(_node(PINNED), _ctx(tmp_path))
    assert not outcome.ok
    assert outcome.wait_until == reset
    assert called == []


def test_a_success_that_began_before_the_limit_does_not_reopen_the_license() -> None:
    hit = _row(state="failed", exhaustion="window_exhausted", window="five_hour", resets_at=NOW + 900, at=NOW - 100, seconds=10)
    older = _row(at=NOW - 300, seconds=250)
    assert usage.blocked([hit, older], NOW, 1800) == {"claude": NOW + 900}
    newer = _row(at=NOW - 50)
    assert usage.blocked([hit, newer], NOW, 1800) == {}


def test_a_tier_no_license_offers_is_refused_before_any_step_runs() -> None:
    low_only = Routes(licenses=(License("c", "claude", {"low": (Choice("haiku"),)}),))
    node = _node()  # tier mid
    assert check_tiers([node], low_only) == []
    high_only = Routes(licenses=(License("c", "claude", {"high": (Choice("opus"),)}),))
    (problem,) = check_tiers([node], high_only)
    assert "no license offers tier 'mid'" in problem


def test_a_retry_resumes_the_nodes_last_claude_session_with_only_the_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = tmp_path / "usage.jsonl"
    usage.append(ledger, _row())
    got: dict[str, object] = {}

    def fake(_n: Node, _c: Context, choice: Pick, prompt: str, _e: dict[str, str]) -> AgentReport:
        got.update(prompt=prompt, resume=choice.resume)
        return _done()

    monkeypatch.setattr(agent_module, "launch_agent", fake)
    ctx = _ctx(tmp_path, attempt=2, feedback="gate red: lint")
    assert routed(ROUTES, ledger)(_node(), ctx).ok
    assert got["resume"] == "sess-0"
    assert "gate red: lint" in str(got["prompt"])
    assert "Implement." not in str(got["prompt"]), "the original prompt is already in the session"
    assert "Implement." in compose(_node(), ctx)


def test_a_missing_session_falls_back_to_a_fresh_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = tmp_path / "usage.jsonl"
    usage.append(ledger, _row())
    calls: list[str | None] = []

    def fake(_n: Node, _c: Context, choice: Pick, _t: str, _e: dict[str, str]) -> AgentReport:
        calls.append(choice.resume)
        if choice.resume:
            return AgentReport(kind="claude", state="failed", verdict="failed", detail="No conversation found with session ID")
        return _done()

    monkeypatch.setattr(agent_module, "launch_agent", fake)
    assert routed(ROUTES, ledger)(_node(), _ctx(tmp_path, attempt=2, feedback="x")).ok
    assert calls == ["sess-0", None]


def test_the_session_is_named_before_launch_and_the_name_is_stable() -> None:
    first = session_id("run-1", "implement", 1)
    assert first == session_id("run-1", "implement", 1)
    assert first != session_id("run-1", "implement", 2)
    inputs = adapter("claude").inputs(Launch(cwd=Path(), prompt="p", timeout_s=1, session=first), "direct", {}, "claude")
    assert inputs.session == first


def test_an_api_key_license_must_say_it_bills_and_claude_only(tmp_path: Path) -> None:
    def routes(extra: str, harness: str = "claude") -> Routes:
        file = tmp_path / "routes.toml"
        file.write_text(
            f'[[license]]\nname = "k"\nharness = "{harness}"\nauth = "api_key"\n{extra}\n[license.models]\nmid = {{ model = "sonnet" }}\n'
        )
        return load_routes(file)

    with pytest.raises(ValueError, match="credits = true"):
        routes("")
    with pytest.raises(ValueError, match="claude harness only"):
        routes("credits = true", "codex")
    (lic,) = routes('credits = true\napi_key_env = "MY_KEY"').licenses
    assert (lic.auth, lic.api_key_env, lic.credits) == ("api_key", "MY_KEY", True)


def test_the_api_key_goes_to_the_launching_agent_only(monkeypatch: pytest.MonkeyPatch) -> None:
    lic = License("k", "claude", {}, credits=True, auth="api_key", api_key_env="MY_KEY")
    monkeypatch.delenv("MY_KEY", raising=False)
    with pytest.raises(ValueError, match="MY_KEY is not set"):
        agent_module._own_key(lic)  # noqa: SLF001
    monkeypatch.setenv("MY_KEY", "secret")
    assert agent_module._own_key(lic) == {"MY_KEY": "secret"}  # noqa: SLF001
    assert "MY_KEY" not in env_for("agent", {"MY_KEY": "secret", "PATH": "/bin"})
    assert "MY_KEY" not in env_for("tool", {"MY_KEY": "secret", "PATH": "/bin"})


@pytest.mark.parametrize(("read_only", "tools"), [(False, "Read,Glob,Grep,Edit,Write,Bash"), (True, "Read,Glob,Grep,Bash")])
def test_a_claude_worker_gets_a_fixed_tool_list_and_no_web_agents_or_mcp(tmp_path: Path, *, read_only: bool, tools: str) -> None:
    chosen = adapter("claude")
    launch = Launch(cwd=tmp_path, prompt="p", timeout_s=1, read_only=read_only)
    argv = chosen.harness({}, tmp_path).launch_spec(chosen.inputs(launch, "direct", {}, "claude")).argv
    assert argv[argv.index("--tools") + 1] == tools
    assert "--strict-mcp-config" in argv
    assert "--restricted" in argv


def test_only_a_budget_the_workflow_file_sets_counts_as_its_own() -> None:
    from yosefactory.app import declared_budget  # noqa: PLC0415

    assert declared_budget(WORKFLOW) is None
    assert load(WORKFLOW).defaults.budget_usd == pytest.approx(2.0), "any-workflow fills 2.0 in; that is no choice"
    assert declared_budget(WORKFLOW.replace("nodes:", "defaults:\n  budget_usd: 7.5\nnodes:")) == pytest.approx(7.5)


def test_a_review_is_not_asked_once_the_run_budget_is_spent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess  # noqa: PLC0415

    from yosefactory import review  # noqa: PLC0415

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    usage.append(usage.ledger_path(repo, {"XDG_STATE_HOME": str(tmp_path / "state")}), _row(cost_usd=1.2))
    ctx = Context("t", repo, {}, "", 1, "run-1", budget_usd=1.0)
    verdict = review._ask("p", _node(), ctx, "sonnet")  # noqa: SLF001
    assert verdict["verdict"] == "unavailable"
    assert "budget" in str(verdict["reason"])
