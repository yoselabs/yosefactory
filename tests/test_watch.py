from __future__ import annotations

import json
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING

import any_workflow

from yosefactory import usage, watch
from yosefactory.routing import DEFAULT, Choice, License, Routes
from yosefactory.serve.fake import FakeRun
from yosefactory.serve.hooks import StartOptions
from yosefactory.watch import Baseline, Limits, NodeLimit, PreflightOptions, ScanOptions, preflight, scan

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

DEFAULT_LIMITS = Limits()
T0 = 1_800_000_000.0
WORKFLOWS = Path(__file__).resolve().parent.parent / "workflows"


class Run:
    def __init__(self, budget: float | None = None, workflow: str = "workflows/bugfix.yaml") -> None:
        self.t = T0
        self.ev: list[dict[str, object]] = []
        self._n = 0
        self.add("run", state="start", task="t", workflow=workflow, base="main", budget_usd=budget)

    def add(self, type_: str, dt: float = 1.0, **f: object) -> None:
        self.t += dt
        self.ev.append({"at": self.t, "type": type_, **f})

    def start(self, node: str = "fix", attempt: int = 1, pid: int = 4242) -> None:
        self.add("start", node=node, attempt=attempt, pid=pid, model="sonnet")

    def end(self, node: str = "fix", attempt: int = 1, cost: float | None = 0.2) -> None:
        self.add("end", node=node, attempt=attempt, status="done", cost_usd=cost)

    def tool(self, text: str, *, ok: bool = True, node: str = "fix", done: bool = True) -> None:
        self._n += 1
        self.add("tool", node=node, attempt=1, id=f"t{self._n}", text=text, done=done, ok=ok, exit=0 if ok else 1, ms=500, out="")

    def edit(self, text: str = "Edit src/a.py", node: str = "fix") -> None:
        self._n += 1
        self.add("tool", node=node, attempt=1, id=f"t{self._n}", text=text, done=True, ok=True, exit=None, ms=5, out="")

    def gate(self, node: str, *, ok: bool, attempt: int = 1) -> None:
        self.add("node", node=node, attempt=attempt, state="start")
        self.add("node", node=node, attempt=attempt, state="end", ok=ok)

    def resume(self, budget: float | None = None) -> None:
        self.add("run", state="start", task="t", workflow="workflows/bugfix.yaml", base="main", budget_usd=budget)

    def tokens(self, out: int = 200, context: int | None = None, window: int = 200_000, compactions: int = 0) -> None:
        self.add(
            "tokens",
            node="fix",
            attempt=1,
            input=3000,
            cached=2500,
            output=out,
            cache_write=0,
            context=context,
            window=window,
            compactions=compactions,
        )

    def finish(self, result: str = "done") -> None:
        self.add("run", state="end", result=result, failed_node="")

    def codes(
        self,
        now: float | None = None,
        *,
        nodes: Mapping[str, NodeLimit] | None = None,
        usual: Baseline | None = None,
        limits: Limits = DEFAULT_LIMITS,
        alive: Callable[[int], bool] | None = None,
    ) -> list[str]:
        return [
            w.code for w in scan("r1", self.ev, ScanOptions(now=now or self.t + 1, nodes=nodes, usual=usual, limits=limits, alive=alive))
        ]


def healthy() -> Run:
    r = Run(budget=2.0)
    r.start()
    for cmd in ("rg -n retry src", "sed -n 1,80p src/a.py", "python -m pytest tests/test_a.py", "git diff --stat"):
        r.tool(cmd, done=False)
        r.tool(cmd)
        r.tokens(300, context=40_000)
    r.tool("python -m pytest tests/test_a.py", ok=False)
    r.tool("python -m pytest tests/test_a.py")
    r.end(cost=0.35)
    r.finish()
    return r


def _up(pid: int) -> bool:
    return True


def _dead(pid: int) -> bool:
    return False


USUAL = Baseline(n=5, cost_usd=0.40, seconds=600.0, output_tokens=2000.0)


def test_healthy_run_is_quiet_live_and_after() -> None:
    r = healthy()
    assert r.codes(now=r.t + 5, nodes={"fix": NodeLimit(1800, 3)}, usual=USUAL, alive=_up) == []
    live = Run(budget=2.0)
    live.start()
    live.tool("rg x", done=False)
    live.tool("rg x")
    assert live.codes(nodes={"fix": NodeLimit(1800, 3)}, usual=USUAL, alive=_up) == []


def test_unusual_comparisons_stay_silent_without_enough_history() -> None:
    r = healthy()
    r.ev[0]["budget_usd"] = None
    r.end("fix", 2, cost=50.0)
    assert r.codes(usual=Baseline(n=2, cost_usd=0.1, seconds=1.0, output_tokens=1.0)) == []
    assert r.codes(usual=Baseline(n=5, cost_usd=None, seconds=None, output_tokens=None)) == []


def test_same_command_again_and_again_says_so_with_the_count() -> None:
    r = Run()
    r.start()
    for _ in range(5):
        r.tool("python -m pytest -x", ok=False)
    (w,) = scan("r1", r.ev, ScanOptions(now=r.t + 1))
    assert (w.code, w.observed, w.expected) == ("repeat", 5, 4)
    assert "5 times in a row" in w.detail
    assert "failed every time" in w.detail


def test_four_repeats_and_a_changed_command_are_not_a_loop() -> None:
    r = Run()
    r.start()
    for _ in range(4):
        r.tool("pytest")
    assert r.codes() == []
    r.tool("pytest -k other")
    r.tool("pytest")
    assert r.codes() == []


def test_many_different_failures_in_a_row() -> None:
    r = Run()
    r.start()
    for i in range(6):
        r.tool(f"cmd-{i}", ok=False)
    assert r.codes() == ["fail_streak"]


def test_a_command_that_never_ends() -> None:
    r = Run()
    r.start()
    r.tool("npm test", done=False)
    assert r.codes(now=r.t + 100) == []
    (w,) = scan("r1", r.ev, ScanOptions(now=r.t + 1000))
    assert w.code == "tool_hung"
    assert "has not ended" in w.detail
    r.finish("failed")
    assert r.codes(now=r.t + 5000) == [], "a finished run has nothing in flight"


def test_a_gate_on_its_last_try_is_named_with_the_workflows_own_limit() -> None:
    r = Run()
    nodes = {"fix": NodeLimit(1800, 1), "checks": NodeLimit(3000, 3)}
    for attempt in range(1, 6):
        r.start("fix", attempt)
    r.gate("checks", ok=False)
    assert r.codes(nodes=nodes) == []
    r.gate("checks", ok=False, attempt=2)
    (w,) = scan("r1", r.ev, ScanOptions(now=r.t + 1, nodes=nodes))
    assert (w.code, w.node, w.observed, w.expected) == ("tries", "checks", 2, 3)
    assert "failed 2 times and is allowed 3 tries" in w.detail


def test_without_a_plan_three_failures_of_one_node_are_flagged() -> None:
    r = Run()
    for attempt in range(1, 4):
        r.gate("checks", ok=False, attempt=attempt)
    assert r.codes() == ["tries"]
    r2 = Run()
    for attempt in range(1, 3):
        r2.gate("checks", ok=False, attempt=attempt)
    assert r2.codes() == []


def test_edits_between_commands_neither_make_nor_break_a_loop() -> None:
    quiet = Run()
    quiet.start()
    for _ in range(6):
        quiet.edit()
    assert quiet.codes() == []
    loop = Run()
    loop.start()
    for _ in range(5):
        loop.tool("pytest -x", ok=False)
        loop.edit()
    assert loop.codes() == ["repeat"]
    converging = Run()
    converging.start()
    for _ in range(6):
        converging.tool("pytest -x", ok=False)
        converging.edit()
    converging.tool("pytest -x", ok=True)
    assert converging.codes() == []


def test_a_resumed_run_is_judged_on_its_newest_segment() -> None:
    r = Run(budget=1.0)
    r.start()
    r.finish("stopped")
    r.resume(budget=None)
    r.start("fix", 2)
    r.tool("npm test", done=False)
    assert r.codes(now=r.t + 100, alive=_up) == []
    assert r.codes(now=r.t + 1000, alive=_up) == ["tool_hung"]
    assert r.codes(now=r.t + 1000, alive=_dead) == ["dead_agent", "tool_hung"]


def test_a_command_left_open_by_an_attempt_that_ended_is_not_hung() -> None:
    r = Run()
    r.start("fix", 1)
    r.tool("npm test", done=False)
    r.end("fix", 1)
    r.start("fix", 2)
    assert r.codes(now=r.t + 2000, alive=_up) == []
    r2 = Run()
    r2.start()
    r2.add("tool", node="fix", attempt=1, id=None, text="sleep 99999", done=False)
    r2.add("tool", node="fix", attempt=1, id=None, text="make", done=False)
    found = scan("r1", r2.ev, ScanOptions(now=r2.t + 2000))
    assert [w.code for w in found] == ["tool_hung", "tool_hung"]
    assert len({w.id for w in found}) == 2


def test_a_dead_run_with_no_end_does_not_warn_for_days() -> None:
    r = Run(budget=1.0)
    r.start()
    r.tool("rg x")
    nodes = {"fix": NodeLimit(1800, 1)}
    assert r.codes(now=r.t + 72 * 3600, nodes=nodes, usual=USUAL, alive=_dead) == []
    assert r.codes(now=r.t + 1800 + 3000, nodes=nodes, alive=_up) == [], "past limit plus grace: a dead attempt, not a slow one"


def test_waiting_between_resumes_is_not_run_time() -> None:
    r = Run()
    r.start()
    r.end(cost=0.1)
    r.finish("waiting")
    r.t += 5.5 * 3600
    r.resume()
    r.start("fix", 2)
    r.end("fix", 2, cost=0.1)
    r.finish("done")
    assert r.codes(now=r.t + 1, usual=USUAL) == []


def test_one_network_blip_is_one_incident() -> None:
    r = Run()
    r.start()
    for _ in range(3):
        r.add("system", dt=1, node="fix", text="Reconnecting")
    assert r.codes() == []
    r.add("system", dt=120, node="fix", text="Reconnecting")
    r.add("error", dt=120, node="fix", text="stream closed")
    assert r.codes() == ["harness"]


def test_context_of_an_attempt_that_ended_is_not_warned() -> None:
    r = Run()
    r.start("fix", 1)
    r.tokens(100, context=190_000)
    r.end("fix", 1)
    r.start("fix", 2)
    assert r.codes() == []


def test_odd_values_do_not_crash_the_scan() -> None:
    r = Run(budget=1.0)
    r.ev.append({"at": T0 + 5, "type": "tool", "node": ["x"], "attempt": {"a": 1}, "id": [1], "text": "t", "done": False})
    r.ev.append({"at": T0 + 6, "type": "tokens", "node": "fix", "output": float("inf"), "context": float("nan"), "window": 1})
    r.ev.append({"at": "soon", "type": "end", "node": "fix", "cost_usd": "free"})
    scan("r1", r.ev, ScanOptions(now=T0 + 2000, usual=USUAL, alive=_up))


def test_node_close_to_its_time_limit() -> None:
    r = Run()
    r.start()
    nodes = {"fix": NodeLimit(1000, 1)}
    assert r.codes(now=r.t + 700, nodes=nodes, alive=_up) == []
    assert r.codes(now=r.t + 850, nodes=nodes, alive=_up) == ["node_time"]


def test_budget_is_judged_per_attempt_and_the_run_total_is_not_over_budget() -> None:
    r = Run(budget=1.0)
    for attempt, cost in enumerate((0.4, 0.4, 0.4), start=1):
        r.start("fix", attempt)
        r.end("fix", attempt, cost=cost)
    assert r.codes() == [], "three healthy attempts: $1.20 in all, never more than $0.40 in one"
    r.start("fix", 4)
    r.end("fix", 4, cost=0.85)
    (near,) = scan("r1", r.ev, ScanOptions(now=r.t + 1))
    assert (near.code, near.node) == ("near_budget", "fix")
    assert "attempt 4" in near.detail
    r.start("fix", 5)
    r.end("fix", 5, cost=1.25)
    (over,) = scan("r1", r.ev, ScanOptions(now=r.t + 1))
    assert (over.code, over.observed, over.expected) == ("over_budget", 1.25, 1.0)


def test_unknown_cost_is_not_zero_and_is_not_over_budget() -> None:
    r = Run(budget=1.0)
    r.start()
    r.end(cost=None)
    (w,) = scan("r1", r.ev, ScanOptions(now=r.t + 1))
    assert w.code == "cost_blind"
    assert w.level == "notice"


def test_far_above_usual_cost_time_and_tokens() -> None:
    r = Run()
    r.start()
    r.tokens(5000)
    r.end(cost=1.0)
    codes = r.codes(now=r.t + 2000, usual=USUAL)
    assert sorted(codes) == ["cost_vs_usual", "time_vs_usual", "tokens_vs_usual"]
    (w,) = [w for w in scan("r1", r.ev, ScanOptions(now=r.t + 2000, usual=USUAL)) if w.code == "cost_vs_usual"]
    assert "usual for this workflow is $0.40" in w.detail
    assert "median of finished runs" in w.detail


def test_context_window_and_compactions() -> None:
    r = Run()
    r.start()
    r.tokens(100, context=100_000)
    assert r.codes() == []
    r.tokens(100, context=180_000)
    assert r.codes() == ["context"]
    r2 = Run()
    r2.start()
    r2.tokens(100, context=60_000, compactions=2)
    assert r2.codes() == ["compactions"]


def test_errors_bunched_together_but_not_one_error_or_old_ones() -> None:
    r = Run()
    r.start()
    r.add("error", node="fix", text="stream closed")
    assert r.codes() == []
    r.add("system", node="fix", text="Reconnecting")
    r.add("system", node="fix", text="RateLimit", detail="429")
    assert r.codes() == ["harness"]
    assert r.codes(now=r.t + 5000) == []
    r.add("system", node="fix", text="no output for 90s")
    assert r.codes() == ["harness"]


def test_agent_process_gone_without_an_end() -> None:
    r = Run()
    r.start(pid=777)
    r.tool("rg x")
    assert r.codes(now=r.t + 10, alive=_dead) == [], "written a moment ago: still settling"
    (w,) = scan("r1", r.ev, ScanOptions(now=r.t + 120, alive=_dead))
    assert w.code == "dead_agent"
    assert scan("r1", r.ev, ScanOptions(now=r.t + 120, alive=_up)) == []
    r.end()
    assert r.codes(now=r.t + 400, alive=_dead) == []


def test_warning_ids_are_stable_between_scans() -> None:
    r = Run()
    r.start()
    for _ in range(5):
        r.tool("pytest", ok=False)
    first = {w.id for w in scan("r1", r.ev, ScanOptions(now=r.t + 1))}
    r.tool("pytest", ok=False)
    assert {w.id for w in scan("r1", r.ev, ScanOptions(now=r.t + 90))} == first


def _plan(name: str) -> any_workflow.Plan:
    return any_workflow.compile_plan(any_workflow.load((WORKFLOWS / name).read_text(encoding="utf-8")))


def _all_present(exe: str) -> str:
    return "/usr/bin/x"


def test_shipped_workflows_pass_preflight_quietly() -> None:
    for name in ("direct.yaml", "bugfix.yaml"):
        assert preflight(_plan(name), PreflightOptions(routes=DEFAULT, which=_all_present, now=T0)) == [], name


def test_worst_case_counts_the_loops_like_the_runner() -> None:
    launches, seconds = watch.worst_case(_plan("bugfix.yaml"))
    assert launches == 8, "reproduce 3x; fix once, twice more for proof, twice more for checks"
    assert seconds > 0


def test_a_workflow_that_can_loop_too_long_is_flagged() -> None:
    plan = _plan("bugfix.yaml")
    found = preflight(plan, PreflightOptions(which=_all_present, now=T0, limits=Limits(max_agent_launches=5)))
    (w,) = found
    assert w.code == "loop_bound"
    assert "launches the agent" in w.detail


def test_missing_programs_are_named() -> None:
    plan = _plan("bugfix.yaml")
    found = preflight(plan, PreflightOptions(which=lambda exe: None if exe == "just" else "/bin/x", now=T0))
    assert {(w.code, w.observed) for w in found} == {("missing_tool", "just")}
    assert len(found) == 1, "only checks runs it: install is a named step since the workflows took their new form"

    routes = Routes(
        licenses=(License("claude", "claude", {"mid": (Choice("sonnet"),)}), License("codex", "codex", {"mid": (Choice("gpt-5"),)}))
    )
    some = preflight(plan, PreflightOptions(routes=routes, which=lambda exe: None if exe == "codex" else "/bin/x", now=T0))
    assert [(w.code, w.level) for w in some] == [("missing_tool", "notice")]
    none = preflight(plan, PreflightOptions(routes=routes, which=lambda exe: None if exe in {"codex", "claude"} else "/bin/x", now=T0))
    assert [(w.code, w.level) for w in none] == [("missing_tool", "warn")]


def _routes() -> Routes:
    return Routes(
        licenses=(License("claude", "claude", {"mid": (Choice("sonnet"),)}), License("codex", "codex", {"mid": (Choice("gpt-5"),)}))
    )


def _spent(license_: str, until: float) -> dict[str, object]:
    return {"license": license_, "model": "m", "at": T0, "exhaustion": "window_exhausted", "resets_at": until}


def test_quota_one_license_is_a_notice_and_all_is_a_warning() -> None:
    plan = _plan("direct.yaml")
    one = preflight(plan, PreflightOptions(routes=_routes(), usage_rows=[_spent("claude", T0 + 3600)], which=_all_present, now=T0 + 10))
    assert [(w.code, w.level) for w in one] == [("quota", "notice")]
    both = preflight(
        plan,
        PreflightOptions(
            routes=_routes(), usage_rows=[_spent("claude", T0 + 3600), _spent("codex", T0 + 7200)], which=_all_present, now=T0 + 10
        ),
    )
    assert [(w.code, w.level) for w in both] == [("quota", "warn")]
    reopened = preflight(
        plan, PreflightOptions(routes=_routes(), usage_rows=[_spent("claude", T0 + 3600)], which=_all_present, now=T0 + 4000)
    )
    assert reopened == []


def test_a_budget_under_the_usual_cost() -> None:
    plan = _plan("direct.yaml")
    (w,) = preflight(plan, PreflightOptions(which=_all_present, now=T0, usual=USUAL, budget_usd=0.1))
    assert w.code == "budget_low"
    assert preflight(plan, PreflightOptions(which=_all_present, now=T0, usual=USUAL, budget_usd=1.0)) == []
    assert preflight(plan, PreflightOptions(which=_all_present, now=T0, usual=Baseline(2, 5.0), budget_usd=0.1)) == []


def _finished(repo: Path, run: str, cost: float, workflow: str = "workflows/fake.yaml") -> None:
    f = FakeRun(repo, run, clock=count(T0, 10.0).__next__)
    f.record.start(StartOptions(task="t", workflow=workflow, base="main", budget_usd=2.0))
    f.node_start("implement", model="sonnet")
    f.tokens("implement", input_=3000, cached=2500, output=500)
    f.node_end("implement", cost_usd=cost)
    f.record.end("done", "")


def test_scan_repo_reads_the_files_and_compares_with_finished_runs(tmp_path: Path) -> None:
    for i in range(3):
        _finished(tmp_path, f"old-{i}", 0.30)
    _finished(tmp_path, "pricey", 1.50)
    quiet = FakeRun(tmp_path, "quiet", clock=count(T0, 10.0).__next__)
    quiet.record.start(StartOptions(task="t", workflow="workflows/fake.yaml", base="main", budget_usd=2.0))
    quiet.node_start("implement")
    quiet.node_end("implement", cost_usd=0.31)
    quiet.record.end("done", "")
    result = watch.scan_repo(tmp_path, now=T0 + 100, alive=_up)
    assert isinstance(result["by_run"], dict)
    assert set(result["by_run"]) == {"pricey"}
    assert isinstance(result["warnings"], list)
    warnings: list[dict[str, object]] = result["warnings"]
    (w,) = warnings
    assert (w["code"], w["run"], w["unit"]) == ("cost_vs_usual", "pricey", "usd")
    json.dumps(result)


def test_a_torn_last_line_and_an_empty_repo_do_not_break_the_scan(tmp_path: Path) -> None:
    assert watch.scan_repo(tmp_path)["warnings"] == []
    events = tmp_path / ".yose" / "events"
    events.mkdir(parents=True)
    (events / "r.jsonl").write_text('{"at": 1, "type": "run", "state": "start"}\n{"at": 2, "type"', encoding="utf-8")
    assert watch.scan_repo(tmp_path, now=10)["warnings"] == []


def test_usage_ledger_import_is_the_real_one() -> None:
    assert usage.blocked([_spent("claude", T0 + 100)], T0, 1800) == {"claude/m": T0 + 100}


def test_baseline_until_ignores_a_later_finish_and_a_later_resume() -> None:
    runs = {}
    for name in ("a", "b", "c"):
        r = Run()
        r.start()
        r.end(cost=0.3)
        r.finish()
        runs[name] = r.ev
    cut = T0 + 100
    late = Run()
    late.start()
    late.end(cost=9.0)
    late.add("run", dt=200, state="end", result="done", failed_node="")
    runs["late"] = late.ev
    resumed = Run()
    resumed.start()
    resumed.end(cost=0.3)
    resumed.finish()
    resumed.t = cut + 1
    resumed.resume()
    resumed.end(attempt=2, cost=9.0)
    runs["resumed"] = resumed.ev
    then = watch.baseline(runs, "workflows/bugfix.yaml", until=cut)
    assert (then.n, then.cost_usd) == (4, 0.3)
    assert watch.baseline(runs, "workflows/bugfix.yaml", until=T0 - 1, limits=Limits(history_min=0)) == Baseline(0)


def test_scan_repo_takes_the_history_minimum_and_the_multiple_from_its_limits(tmp_path: Path) -> None:
    for i in range(2):
        _finished(tmp_path, f"old-{i}", 0.30)
    _finished(tmp_path, "pricey", 0.75)

    def flagged(limits: Limits) -> set[str]:
        by_run = watch.scan_repo(tmp_path, now=T0 + 100, limits=limits, alive=_up)["by_run"]
        assert isinstance(by_run, dict)
        return set(by_run)

    assert flagged(Limits()) == set()
    assert flagged(Limits(history_min=2)) == {"pricey"}
    assert flagged(Limits(history_min=2, usual_cost=3.0)) == set()


def test_cost_excess_says_at_least_when_only_part_of_the_cost_is_reported() -> None:
    r = Run()
    r.start()
    r.end(cost=1.00001)
    assert watch.cost_excess(r.ev, USUAL, Limits()) == watch.CostExcess(1.00001, 0.40, at_least=False)
    r.end(attempt=2, cost=None)
    assert watch.cost_excess(r.ev, USUAL, Limits()) == watch.CostExcess(1.00001, 0.40, at_least=True)
    (w,) = [w for w in scan("r1", r.ev, ScanOptions(now=r.t + 1, usual=USUAL)) if w.code == "cost_vs_usual"]
    assert w.detail.startswith("at least $1.00 so far")
    assert watch.cost_excess(r.ev, USUAL, Limits(usual_cost=3.0)) is None
    assert watch.cost_excess(r.ev, None, Limits()) is None
