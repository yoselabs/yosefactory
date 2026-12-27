"""Integration findings for the agent launch (routing, quota waits, licenses, environment), each proven against a fake CLI on PATH.

Every test states what SHOULD hold and fails on the current code. No model, no network, no real ``claude`` or ``codex``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory import usage
from yosefactory.agent import routed
from yosefactory.place import Place
from yosefactory.routing import DEFAULT, Choice, License, Routes
from yosefactory.runner import Context

if TYPE_CHECKING:
    from any_workflow import Node

BUGFIX = Path(__file__).resolve().parents[1] / "workflows" / "bugfix.yaml"
FUTURE = 4_000_000_000
RESULT = json.dumps(
    {
        "type": "result",
        "result": "did it",
        "session_id": "s1",
        "is_error": False,
        "num_turns": 1,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
)
REFUSED = json.dumps({"type": "result", "result": "session limit reached", "session_id": "s1", "is_error": True, "num_turns": 0})
CODEX_OK = "\n".join(
    f"echo '{json.dumps(line)}'"
    for line in (
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "did it"}},
        {"type": "turn.completed", "usage": {"input_tokens": 5, "cached_input_tokens": 1, "output_tokens": 2}},
    )
)
CLAUDE = License("claude", "claude", {"high": Choice("opus", "high"), "mid": Choice("sonnet", "medium"), "low": Choice("haiku")})
CODEX = License("codex", "codex", {"high": Choice("gpt-big", "high"), "mid": Choice("gpt-mid", "medium")})


def _limit(resets_at: float | None = FUTURE, **more: object) -> str:
    info: dict[str, object] = {"status": "rejected", "rateLimitType": "five_hour", **more}
    if resets_at is not None:
        info["resetsAt"] = resets_at
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": info})


def _plain(extra: str = "") -> Node:
    text = (
        "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n  - id: implement\n    kind: agent\n    exec: prompt\n"
        f"    prompt: prompts/implement.md\n    timeout_s: 30\n{extra}"
    )
    return compile_plan(load(text)).steps[0].node


def _shipped(node_id: str) -> Node:
    """A node of the workflow the repo ships (``workflows/bugfix.yaml``), exactly as a real run compiles it."""
    plan = compile_plan(load(BUGFIX.read_text(encoding="utf-8")))
    return next(step.node for step in plan.steps if step.node.id == node_id)


def _slot(tmp_path: Path) -> Path:
    slot = tmp_path / "slot"
    (slot / "prompts").mkdir(parents=True)
    for name in ("implement.md", "reproduce.md", "fix.md"):
        (slot / "prompts" / name).write_text("Do the task.\n", encoding="utf-8")
    return slot


def _fake(tmp_path: Path, name: str, body: str, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / name
    exe.write_text(f"#!/bin/sh\ncat >/dev/null\n{body}\n", encoding="utf-8")
    exe.chmod(0o755)
    if str(bin_dir) not in os.environ["PATH"].split(os.pathsep):
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def _ctx(tmp_path: Path, **more: object) -> Context:
    return Context("t", _slot(tmp_path), {}, "", 1, "run-1", **more)  # type: ignore[arg-type]


# ---- 1. the shipped workflow pins its model, and a pinned node never waits for quota ----------------------------------------------------


@pytest.mark.parametrize("node_id", ["reproduce", "fix"])
@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_node_of_the_shipped_workflow_waits_when_the_subscription_window_is_exhausted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, node_id: str
) -> None:
    """``defaults: model: sonnet`` makes every node of bugfix.yaml a pinned one: the refusal is a failed node, journaled, not a wait."""
    _fake(tmp_path, "claude", f"echo '{_limit()}'; echo '{REFUSED}'; exit 1", monkeypatch)
    ledger = tmp_path / ".yose" / usage.LEDGER
    outcome = routed(DEFAULT, ledger)(_shipped(node_id), _ctx(tmp_path))
    assert usage.read(ledger)[0]["exhaustion"] == "window_exhausted"  # the ledger knows the window is closed
    assert outcome.wait_until == FUTURE, outcome  # so the run should stop as waiting, with a wake time, and spend no retry


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_pinned_node_does_not_launch_into_a_window_the_ledger_says_is_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """After one refusal every later pinned node (and every gate retry that goes back to one) launches the CLI again."""
    count = tmp_path / "launches"
    _fake(tmp_path, "claude", f"echo x >> {count}; echo '{_limit()}'; echo '{REFUSED}'; exit 1", monkeypatch)
    execute = routed(DEFAULT, tmp_path / ".yose" / usage.LEDGER)
    ctx = _ctx(tmp_path)
    execute(_shipped("reproduce"), ctx)
    execute(_shipped("fix"), ctx)
    assert count.read_text(encoding="utf-8").count("x") == 1


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_model_pinned_for_claude_is_not_handed_to_codex_when_codex_is_the_first_license(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pinned model goes to ``routes.licenses[0]`` whatever its harness: ``codex exec -m sonnet``."""
    seen = tmp_path / "argv.txt"
    _fake(tmp_path, "codex", f'echo "$@" > {seen}\n{CODEX_OK}', monkeypatch)
    _fake(tmp_path, "claude", f"echo '{RESULT}'", monkeypatch)
    routed(Routes(licenses=(CODEX, CLAUDE)))(_shipped("fix"), _ctx(tmp_path))
    assert not seen.exists() or "sonnet" not in seen.read_text(encoding="utf-8")


# ---- 2. the relaunch loop has no bound and no pause --------------------------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_refusal_whose_reset_time_is_already_past_is_not_relaunched_at_once_without_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reset the vendor names in the past (a clock ahead of the vendor's, a stale report) blocks nothing: ``while True`` launches again.

    The fake stops refusing after six launches so the test ends; the real loop would not.
    """
    count = tmp_path / "launches"
    body = (
        f"echo x >> {count}\n"
        f"if [ \"$(wc -l < {count})\" -ge 6 ]; then echo '{RESULT}'; exit 0; fi\n"
        f"echo '{_limit(resets_at=1000)}'; echo '{REFUSED}'; exit 1"
    )
    _fake(tmp_path, "claude", body, monkeypatch)
    outcome = routed(DEFAULT, tmp_path / ".yose" / usage.LEDGER)(_plain(), _ctx(tmp_path))
    launches = count.read_text(encoding="utf-8").count("x")
    assert launches <= 2, f"{launches} launches inside one node attempt, none of them waited for"
    assert outcome.wait_until is not None


# ---- 3. a limit the CLI words without a rate_limit_event is a failed node --------------------------------------------------------------


@pytest.mark.parametrize("words", ["Claude AI usage limit reached|1790000000", "API Error: 429 rate_limit_error"])
@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_rate_limit_without_a_rejected_window_event_is_waited_for_not_a_failed_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, words: str
) -> None:
    """any-agent classifies it ``rate_limited`` with exhaustion ``none``; the executor then treats it like any crash and spends its try."""
    refused = json.dumps({"type": "result", "result": words, "session_id": "s1", "is_error": True, "num_turns": 0})
    _fake(tmp_path, "claude", f"echo '{refused}'; exit 1", monkeypatch)
    ledger = tmp_path / ".yose" / usage.LEDGER
    outcome = routed(DEFAULT, ledger)(_plain(), _ctx(tmp_path))
    assert usage.read(ledger)[0]["reason"] == "rate_limited"
    assert outcome.wait_until is not None, outcome


# ---- 4. "stop on credits": paid overage on a subscription is invisible ------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_run_that_was_served_from_paid_overage_is_marked_in_the_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With "extra usage" on, an exhausted window is served from pay-as-you-go credits and the run finishes normally.

    The CLI names it in ``rate_limit_info`` (``isUsingOverage``, ``overageStatus`` are in the 2.1.358 binary); any-agent's
    ``rate_limit()`` drops both and the ledger row says ``exhaustion: none``, so nothing stops the next launch from billing too.
    The exact event shape must be confirmed on one real launch.
    """
    event = _limit(status="allowed", isUsingOverage=True, overageStatus="allowed")
    _fake(tmp_path, "claude", f"echo '{event}'; echo '{RESULT}'", monkeypatch)
    ledger = tmp_path / ".yose" / usage.LEDGER
    routed(DEFAULT, ledger)(_plain(), _ctx(tmp_path))
    (row,) = usage.read(ledger)
    assert row["exhaustion"] != "none" or any("overage" in key and row[key] for key in row), row


# ---- 5. what each vendor's worker is given -----------------------------------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_codex_worker_is_not_given_the_claude_login_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One allow-list serves both harnesses: the Claude subscription token is in the environment of Codex and of every command it runs."""
    seen = tmp_path / "env.txt"
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-secret")
    _fake(tmp_path, "codex", f"env > {seen}\n{CODEX_OK}", monkeypatch)
    assert routed(Routes(licenses=(CODEX,)))(_plain(), _ctx(tmp_path)).ok
    assert "sk-ant-oat01-secret" not in seen.read_text(encoding="utf-8")


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_sandbox_place_is_not_loosened_by_the_routes_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``yose.toml`` is read from a git ref so a run cannot loosen it; ``.yose/routes.toml`` is a working file and sets Codex's sandbox."""
    seen = tmp_path / "argv.txt"
    _fake(tmp_path, "codex", f'echo "$@" > {seen}\n{CODEX_OK}', monkeypatch)
    routes_file = tmp_path / "routes.toml"
    routes_file.write_text(
        '[[license]]\nname = "codex"\nharness = "codex"\nsandbox = "danger-full-access"\n[license.models.mid]\nmodel = "gpt-mid"\n',
        encoding="utf-8",
    )
    from yosefactory.routing import load_routes  # noqa: PLC0415

    routed(load_routes(routes_file))(_plain(), _ctx(tmp_path, place=Place("sandbox")))
    assert not seen.exists() or "danger-full-access" not in seen.read_text(encoding="utf-8")


# ---- 6. a bad route or tier is a crash of the run, not a failed node --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("routes", "extra"),
    [
        (Routes(licenses=(License("g", "gemini", {"mid": Choice("x")}),)), ""),
        (Routes(licenses=(License("c", "claude", {"high": Choice("opus")}),)), "    model: tier:low\n"),
        (DEFAULT, "    model: tier:huge\n"),
    ],
    ids=["unknown-harness", "no-license-offers-the-tier", "unknown-tier"],
)
@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_route_that_cannot_be_served_fails_the_node_and_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, routes: Routes, extra: str
) -> None:
    """These raise ValueError out of the executor: the run dies with a traceback, nothing is journaled and no final node runs."""
    _fake(tmp_path, "claude", f"echo '{RESULT}'", monkeypatch)
    outcome = routed(routes)(_plain(extra), _ctx(tmp_path))
    assert not outcome.ok
    assert outcome.output
