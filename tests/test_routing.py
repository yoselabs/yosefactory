from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory.routing import DEFAULT, Choice, License, Pick, Routes, Wait, load_routes, pick, routes_path, spare, tier_of

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node

NOW = 1_800_000_000.0
WEEK = 7 * 24 * 3600
CLAUDE = License("claude", "claude", {"high": (Choice("opus", "high"),), "mid": (Choice("sonnet"),), "low": (Choice("haiku"),)})
CODEX = License("codex", "codex", {"high": (Choice("gpt-big", "high"),), "mid": (Choice("gpt-mid"),)})
ROUTES = Routes(licenses=(CLAUDE, CODEX), roles={"review": "high"})


def _node(extra: str) -> Node:
    text = (
        f"schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n  - id: n\n    kind: agent\n    exec: prompt\n    prompt: p.md\n{extra}"
    )
    return compile_plan(load(text)).steps[0].node


def test_a_node_runs_mid_unless_its_role_or_its_model_says_otherwise() -> None:
    assert tier_of(_node(""), ROUTES, 1) == ("mid", None)
    assert tier_of(_node("    role: review\n"), ROUTES, 1) == ("high", None)
    assert tier_of(_node("    role: review\n    model: tier:low\n"), ROUTES, 1) == ("low", None)
    assert tier_of(_node("    model: opus\n"), ROUTES, 1) == ("", Choice("opus"))
    with pytest.raises(ValueError, match="unknown tier"):
        tier_of(_node("    model: tier:huge\n"), ROUTES, 1)


def test_the_third_attempt_goes_one_tier_up() -> None:
    assert tier_of(_node(""), ROUTES, 2)[0] == "mid"
    assert tier_of(_node(""), ROUTES, 3)[0] == "high"
    assert tier_of(_node("    model: tier:high\n"), ROUTES, 3)[0] == "high"


def test_the_first_license_serves_while_it_is_open() -> None:
    got = pick(ROUTES, "mid", {}, NOW)
    assert isinstance(got, Pick)
    assert (got.license.name, got.choice.model, got.tier) == ("claude", "sonnet", "mid")


def test_an_exhausted_license_is_skipped_for_the_next_one() -> None:
    got = pick(ROUTES, "mid", {"claude": NOW + 3 * 3600}, NOW)
    assert isinstance(got, Pick)
    assert got.license.name == "codex"
    assert "claude is exhausted" in got.why


def test_a_first_license_that_resets_soon_is_waited_for() -> None:
    got = pick(ROUTES, "mid", {"claude": NOW + 300}, NOW)
    assert got == Wait(NOW + 300, got.why, ("claude",))


def test_with_every_license_exhausted_the_run_waits_for_the_earliest_reset() -> None:
    got = pick(ROUTES, "mid", {"claude": NOW + 4 * 3600, "codex": NOW + 2 * 3600}, NOW)
    assert isinstance(got, Wait)
    assert got.until == NOW + 2 * 3600


def test_a_weekly_model_cap_days_away_sends_the_node_one_tier_down() -> None:
    only = Routes(licenses=(CLAUDE,))
    got = pick(only, "high", {"claude/opus": NOW + 3 * 24 * 3600}, NOW)
    assert isinstance(got, Pick)
    assert (got.choice.model, got.tier) == ("sonnet", "mid")
    assert "wait too long" in got.why
    short = pick(only, "high", {"claude/opus": NOW + 3600}, NOW)
    assert isinstance(short, Wait)


def test_spare_weekly_quota_runs_a_mid_node_on_the_strong_model() -> None:
    got = pick(ROUTES, "mid", {}, NOW, spare_on={"claude"})
    assert isinstance(got, Pick)
    assert (got.choice.model, got.tier) == ("opus", "high")
    low = pick(ROUTES, "low", {}, NOW, spare_on={"claude"})
    assert isinstance(low, Pick)
    assert low.choice.model == "haiku"


def test_a_week_is_spare_when_it_is_nearly_over_and_usage_is_far_behind() -> None:
    assert spare(40.0, 10080, NOW + 0.2 * WEEK, NOW), "80% gone, 40% used"
    assert not spare(70.0, 10080, NOW + 0.2 * WEEK, NOW), "on pace"
    assert not spare(10.0, 10080, NOW + 0.6 * WEEK, NOW), "too early to tell"
    assert not spare(10.0, 300, NOW + 600, NOW), "a five-hour window never is"
    assert not spare(10.0, 10080, None, NOW)


def test_a_routes_file_gives_the_licenses_in_order(tmp_path: Path) -> None:
    file = tmp_path / "routes.toml"
    file.write_text(
        'wait_under_s = 60\n[roles]\nreview = "high"\n'
        '[[license]]\nname = "codex"\nharness = "codex"\nsandbox = "workspace-write"\n'
        '[license.models]\nmid = { model = "gpt-mid", effort = "medium" }\n'
        '[[license]]\nname = "claude"\nharness = "claude"\ncredits = true\n[license.models]\nmid = { model = "sonnet" }\n'
        'high = [{ model = "opus", effort = "high" }, { model = "fable" }]\n',
        encoding="utf-8",
    )
    routes = load_routes(file)
    assert [lic.name for lic in routes.licenses] == ["codex", "claude"]
    assert routes.licenses[0].models["mid"] == (Choice("gpt-mid", "medium"),)
    assert (routes.licenses[0].credits, routes.licenses[1].credits) == (False, True)
    assert routes.licenses[1].models["high"] == (Choice("opus", "high"), Choice("fable"))
    assert (routes.wait_under_s, routes.max_wait_s) == (60, DEFAULT.max_wait_s)
    assert routes.roles == {"review": "high"}


def test_a_model_with_its_own_weekly_cap_hands_over_to_the_next_model_of_the_tier() -> None:
    got = pick(DEFAULT, "high", {"claude/opus": NOW + 3 * 24 * 3600}, NOW)
    assert isinstance(got, Pick)
    assert (got.choice.model, got.tier) == ("fable", "high")


def test_no_license_bills_usage_credits_unless_the_routes_say_so() -> None:
    assert not any(lic.credits for lic in DEFAULT.licenses)


def test_routes_are_the_owners_file_and_name_no_path_and_no_unknown_sandbox(tmp_path: Path) -> None:
    assert routes_path({"HOME": str(tmp_path)}) == tmp_path / ".config" / "yose" / "routes.toml"
    assert routes_path({"XDG_CONFIG_HOME": str(tmp_path / "c"), "HOME": "/x"}) == tmp_path / "c" / "yose" / "routes.toml"
    file = tmp_path / "routes.toml"
    for extra in ('exe = "/tmp/elsewhere/not-claude"', 'exe = "../claude"', 'sandbox = "off"', 'exe = "a b"'):
        file.write_text(
            f'[[license]]\nname = "x"\nharness = "claude"\n{extra}\n[license.models]\nmid = {{ model = "m" }}\n', encoding="utf-8"
        )
        with pytest.raises(ValueError, match="bare program name"):
            load_routes(file)
    file.write_text('[[license]]\nname = "x"\nharness = "shell"\n[license.models]\nmid = { model = "m" }\n', encoding="utf-8")
    with pytest.raises(ValueError, match="harness one of"):
        load_routes(file)


def test_a_wait_names_the_plans_it_is_waiting_on_and_only_those() -> None:
    both = pick(ROUTES, "mid", {"claude": NOW + 7200, "codex": NOW + 9000}, NOW)
    assert isinstance(both, Wait)
    assert set(both.plans) == {"claude", "codex"}
    assert both.until == NOW + 7200
