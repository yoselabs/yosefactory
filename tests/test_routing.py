"""The factory's side of routing: the tier a node asks for and the owner's routes file. The pick itself is shelf's any-route."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory.routing import DEFAULT, load_routes, routes_path, tier_of

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node

CONFIG = DEFAULT


def _node(extra: str) -> Node:
    text = (
        f"schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n  - id: n\n    kind: agent\n    exec: prompt\n    prompt: p.md\n{extra}"
    )
    return compile_plan(load(text)).steps[0].node


def test_a_node_runs_mid_unless_its_role_or_its_model_says_otherwise() -> None:
    assert tier_of(_node(""), CONFIG, 1) == ("mid", None)
    assert tier_of(_node("    role: review\n"), CONFIG, 1) == ("high", None)
    assert tier_of(_node("    role: review\n    model: tier:low\n"), CONFIG, 1) == ("low", None)
    with pytest.raises(ValueError, match="unknown tier"):
        tier_of(_node("    model: tier:huge\n"), CONFIG, 1)


def test_a_literal_model_pins_the_node_by_alias_or_by_harness_and_id() -> None:
    tier, model = tier_of(_node("    model: opus\n"), CONFIG, 1)
    assert model is not None
    assert (tier, model.provider, model.id) == ("", "claude", "claude-opus-5-6")
    _, other = tier_of(_node("    model: codex:gpt-next\n"), CONFIG, 1)
    assert other is not None
    assert (other.provider, other.id) == ("codex", "gpt-next")
    with pytest.raises(ValueError, match="unknown model"):
        tier_of(_node("    model: gpt-0\n"), CONFIG, 1)


def test_the_third_attempt_goes_one_tier_up() -> None:
    assert tier_of(_node(""), CONFIG, 2)[0] == "mid"
    assert tier_of(_node(""), CONFIG, 3)[0] == "high"
    assert tier_of(_node("    model: tier:high\n"), CONFIG, 3)[0] == "high"


def test_by_default_one_claude_plan_runs_without_credits_and_may_step_down() -> None:
    (only,) = DEFAULT.routes.licenses
    assert (only.provider, only.credits, DEFAULT.routes.step_down) == ("claude", False, True)
    assert DEFAULT.routes.roles["review"] == "high"


def test_a_routes_file_gives_the_licenses_the_tiers_and_the_factorys_own_settings(tmp_path: Path) -> None:
    file = tmp_path / "routes.toml"
    file.write_text(
        'wait_under_s = 60\nescalate_from = 2\n[roles]\nreview = "high"\n[tiers]\nhigh = ["opus", "fable"]\n'
        '[[license]]\nname = "chatgpt"\nprovider = "codex"\nsandbox = "workspace-write"\n'
        '[[license]]\nname = "claude-max"\nprovider = "claude"\ncredits = true\n',
        encoding="utf-8",
    )
    config = load_routes(file)
    assert [lic.name for lic in config.routes.licenses] == ["chatgpt", "claude-max"]
    assert [lic.credits for lic in config.routes.licenses] == [False, True]
    assert [m.alias for m in config.routes.catalog.tier("high")] == ["opus", "fable"]
    assert (config.routes.wait_under_s, config.routes.step_down, config.escalate_from, dict(config.routes.roles)) == (
        60,
        True,
        2,
        {"review": "high"},
    )


def test_routes_are_the_owners_file_and_name_no_path_and_no_unknown_sandbox(tmp_path: Path) -> None:
    assert routes_path({"HOME": str(tmp_path)}) == tmp_path / ".config" / "yose" / "routes.toml"
    assert routes_path({"XDG_CONFIG_HOME": str(tmp_path / "c"), "HOME": "/x"}) == tmp_path / "c" / "yose" / "routes.toml"
    file = tmp_path / "routes.toml"
    for extra in ('exe = "/tmp/elsewhere/not-claude"', 'exe = "../claude"', 'sandbox = "off"', 'exe = "a b"'):
        file.write_text(f'[[license]]\nname = "x"\nprovider = "claude"\n{extra}\n', encoding="utf-8")
        with pytest.raises(ValueError, match=r"bare program|sandbox"):
            load_routes(file)
