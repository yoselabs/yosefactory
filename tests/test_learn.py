"""The learning loop on made-up run histories, most of them built to mislead it."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import any_workflow
import pytest

from yosefactory import learn, lessons
from yosefactory.history import DAY, Record, cause_of, read
from yosefactory.lessons import Lesson, Terms
from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node

WORKFLOW = """\
schema: factory.workflow/2
name: bugfix
version: 1
nodes:
  - id: implement
    kind: agent
    prompt: p.md
  - id: checks
    kind: gate
    exec: shell
    argv: [just, check]
    depends_on: [implement]
    retry: {max: 3, goto: implement}
"""
AGENT, GATE = (step.node for step in any_workflow.compile_plan(any_workflow.load(WORKFLOW)).steps)
NOW = 400 * DAY
LINT = "checks/gate:lint"


def _run(i: int, task: str, *hits: str, day: float = 390, state: str = "done", workflow: str = "bugfix") -> Record:
    return Record(f"r{i}", day * DAY + i, task, workflow, state, tuple(hits))


def _spread(n: int, hit_tasks: int, signature: str = LINT, *, days: int = 5, workflow: str = "bugfix") -> list[Record]:
    """``n`` tasks over ``days`` days; the first ``hit_tasks`` of them hit ``signature`` once and then recover."""
    return [_run(i, f"task{i}", *([signature] if i < hit_tasks else []), day=380 + i % days, workflow=workflow) for i in range(n)]


def _rule(**changes: object) -> Lesson:
    base = Lesson("L-1", "rule", "bugfix", LINT, "Run lint before you finish.", 300 * DAY, "deni")
    return replace(base, **changes)  # type: ignore[arg-type]


def _lived(
    lesson: Lesson, n: int, *, with_rule: float, without: float, start: float, before: list[Record] | None = None, fail_with: float = 0
) -> list[Record]:
    """``n`` more tasks, one a day from ``start``, put in a group the way a real run would be. In each group the given share
    of tasks hits the lesson's cause, spread evenly."""
    history = list(before or [])
    seen = {True: 0, False: 0}
    for i in range(n):
        at = start + i * DAY / 4
        task = f"{lesson.id}-{start}-{i}"
        applied, held = lessons.for_task([lesson], history, lesson.workflow, task, at)
        if not applied and not held:
            break
        treated = bool(applied)
        j, share = seen[treated], with_rule if treated else without
        seen[treated] += 1
        hit = int((j + 1) * share) > int(j * share)
        failed = treated and int((j + 1) * fail_with) > int(j * fail_with)
        ids = (lesson.id,)
        history.append(
            Record(
                task,
                at,
                task,
                lesson.workflow,
                "failed" if failed else "done",
                (lesson.signature,) if hit else (),
                applied=ids if treated else (),
                held=() if treated else ids,
            )
        )
    return history


# --- what gets proposed ------------------------------------------------------------------------------------------------


def test_a_gate_step_failing_across_days_becomes_one_rule_proposal() -> None:
    proposals, more = learn.propose(_spread(10, 4), [], NOW)
    assert more == 0
    (p,) = proposals
    assert (p.kind, p.signature, p.tasks_hit, p.tasks_seen) == ("rule", LINT, 4, 10)
    assert "`just lint`" in p.text
    assert len(p.runs) == 4


def test_one_task_retried_ten_times_is_one_task_not_a_pattern() -> None:
    history = [_run(i, "the-hard-one", LINT, day=380 + i) for i in range(10)] + _spread(6, 0)
    assert learn.propose(history, [], NOW) == ([], 0)


def test_a_rare_cause_among_many_clean_tasks_is_not_proposed() -> None:
    assert learn.propose(_spread(200, 3), [], NOW) == ([], 0)


def test_a_burst_on_one_day_is_a_ticket_about_the_base_not_a_rule() -> None:
    history = [_run(i, f"task{i}", "checks/gate:test", day=395) for i in range(6)] + _spread(4, 0)
    ((p,), _) = learn.propose(history, [], NOW)
    assert p.kind == "ticket"
    assert "all on one day" in p.why


def test_agent_and_tool_failures_never_become_prompt_rules() -> None:
    history = _spread(10, 5, "implement/agent:failed") + _spread(10, 5, "install/tool:failed", workflow="direct")
    proposals, _ = learn.propose(history, [], NOW)
    assert {p.kind for p in proposals} == {"ticket"}
    assert len(proposals) == 2


def test_old_failures_outside_the_window_are_not_counted() -> None:
    old = [replace(r, at=r.at - 60 * DAY) for r in _spread(10, 6)]
    assert learn.propose(old, [], NOW) == ([], 0)


def test_at_most_three_proposals_however_many_causes_repeat() -> None:
    history = [_run(i, f"task{i}", *(f"checks/gate:s{k}" for k in range(7)), day=380 + i % 4) for i in range(8)]
    proposals, more = learn.propose(history, [], NOW)
    assert (len(proposals), more) == (3, 4)


def test_the_cause_is_the_failed_step_not_the_log_text() -> None:
    a = cause_of(GATE, "## lint: FAIL (changed)\nE501 line too long at a.py:3\ntook 1.2s")
    b = cause_of(GATE, "## lint: fail (tests changed)\nF401 unused import\ntook 9.8s\n\n## test: fail (x)\n1 failed")
    assert a == ("gate:lint",)
    assert b == ("gate:lint", "gate:test")
    assert cause_of(AGENT, "stopped: budget reached after a long answer...") == ("agent:stopped",)


# --- a rule has to prove itself, and keep proving itself ---------------------------------------------------------------


def test_a_rule_on_trial_goes_to_half_the_tasks_and_every_run_of_a_task_is_treated_alike() -> None:
    rule = _rule(accepted_at=NOW - DAY)
    groups = [bool(lessons.for_task([rule], [], "bugfix", f"task{i}", NOW)[0]) for i in range(200)]
    assert 70 < sum(groups) < 130
    assert groups == [bool(lessons.for_task([rule], [], "bugfix", f"task{i}", NOW + 5)[0]) for i in range(200)]
    assert lessons.for_task([rule], [], "direct", "task1", NOW) == ([], [])


def test_everything_got_better_after_the_rule_but_also_without_it_so_it_is_dropped() -> None:
    """The before-and-after trap: the cause was at 60% before, and falls to 10% for tasks with the rule AND for tasks without."""
    rule = _rule()
    history = _lived(
        rule, 40, with_rule=0.1, without=0.1, start=rule.accepted_at, before=[replace(r, at=r.at - 100 * DAY) for r in _spread(20, 12)]
    )
    state = lessons.status(rule, history, NOW)
    assert (state.state, state.applies) == ("dropped", False)
    assert state.reason.startswith("unproven")
    assert lessons.for_task([rule], history, "bugfix", "a-new-task", NOW) == ([], [])


def test_a_rule_that_really_helps_is_kept_and_still_held_back_from_a_fifth() -> None:
    rule = _rule()
    history = _lived(rule, 30, with_rule=0.1, without=0.6, start=rule.accepted_at)
    state = lessons.status(rule, history, rule.accepted_at + 10 * DAY)
    assert (state.state, state.applies, state.holdout) == ("kept", True, 0.2)
    assert state.with_rule.rate < state.without_rule.rate


def test_a_small_difference_is_not_proof() -> None:
    rule = _rule()
    history = _lived(rule, 30, with_rule=0.3, without=0.4, start=rule.accepted_at)
    assert lessons.status(rule, history, NOW).state == "dropped"


def test_a_rule_whose_tasks_fail_more_is_dropped_before_the_trial_ends() -> None:
    rule = _rule()
    history = _lived(rule, 24, with_rule=0.0, without=0.5, fail_with=0.6, start=rule.accepted_at)
    state = lessons.status(rule, history, rule.accepted_at + 8 * DAY)
    assert state.state == "dropped"
    assert state.reason.startswith("harm")


def test_a_trial_without_enough_tasks_runs_until_its_deadline_and_then_ends() -> None:
    rule = _rule()
    history = _lived(rule, 6, with_rule=0.0, without=1.0, start=rule.accepted_at)
    assert lessons.status(rule, history, rule.accepted_at + 44 * DAY).state == "trial"
    late = lessons.status(rule, history, rule.accepted_at + 46 * DAY)
    assert (late.state, late.applies) == ("dropped", False)


def test_a_task_run_twenty_times_counts_once_in_a_trial() -> None:
    rule = _rule(terms=Terms(trial_tasks=4))
    again = [Record(f"again{i}", rule.accepted_at + i, "stubborn", "bugfix", "failed", (LINT,), held=(rule.id,)) for i in range(20)]
    state = lessons.status(rule, again, NOW - 60 * DAY)
    assert (state.without_rule.tasks, state.without_rule.hit) == (1, 1)


def test_a_task_seen_in_both_groups_is_left_out() -> None:
    rule = _rule()
    mixed = [
        Record("a", rule.accepted_at + 1, "t", "bugfix", "done", (LINT,), applied=(rule.id,)),
        Record("b", rule.accepted_at + 2, "t", "bugfix", "done", (), held=(rule.id,)),
    ]
    state = lessons.status(rule, mixed, rule.accepted_at + DAY)
    assert state.with_rule.tasks + state.without_rule.tasks == 0


def test_a_kept_rule_is_retired_when_the_cause_goes_away_by_itself() -> None:
    rule = _rule()
    trial = _lived(rule, 30, with_rule=0.1, without=0.6, start=rule.accepted_at)
    history = _lived(rule, 60, with_rule=0.0, without=0.0, start=rule.accepted_at + 10 * DAY, before=trial)
    state = lessons.status(rule, history, rule.accepted_at + 30 * DAY)
    assert (state.state, state.applies) == ("retired", False)
    assert state.reason.startswith("cause gone")
    assert state.ended_at is not None
    report = learn.report(history, [rule], state.ended_at + 91 * DAY)
    assert report["prunable"] == [rule.id]


def test_a_kept_rule_is_retired_when_it_stops_helping() -> None:
    rule = _rule()
    trial = _lived(rule, 30, with_rule=0.1, without=0.6, start=rule.accepted_at)
    history = _lived(rule, 60, with_rule=0.4, without=0.3, start=rule.accepted_at + 10 * DAY, before=trial)
    assert lessons.status(rule, history, NOW).reason.startswith("no longer helps")


def test_a_kept_rule_that_keeps_winning_stays() -> None:
    rule = _rule()
    trial = _lived(rule, 30, with_rule=0.1, without=0.6, start=rule.accepted_at)
    history = _lived(rule, 130, with_rule=0.1, without=0.5, start=rule.accepted_at + 10 * DAY, before=trial)
    assert lessons.status(rule, history, rule.accepted_at + 50 * DAY).state == "kept"


def test_history_alone_cannot_switch_a_lesson_on() -> None:
    forged = [Record(f"r{i}", NOW - i, f"t{i}", "bugfix", "done", (), applied=("L-fake",)) for i in range(50)]
    assert lessons.for_task([], forged, "bugfix", "t-new", NOW) == ([], [])
    declined = _rule(kind="declined")
    assert lessons.for_task([declined], forged, "bugfix", "t-new", NOW) == ([], [])


# --- what the owner decided stands -------------------------------------------------------------------------------------


def test_an_answered_cause_is_not_proposed_again_while_the_answer_stands() -> None:
    history = _spread(10, 5)
    assert learn.propose(history, [_rule(accepted_at=NOW - DAY)], NOW) == ([], 0)  # on trial
    assert learn.propose(history, [_rule(kind="declined", accepted_at=NOW - 30 * DAY)], NOW) == ([], 0)
    assert learn.propose(history, [_rule(kind="ticket", accepted_at=NOW - 30 * DAY)], NOW) == ([], 0)
    assert len(learn.propose(history, [_rule(kind="declined", accepted_at=NOW - 91 * DAY)], NOW)[0]) == 1


def test_a_cause_that_returns_after_its_fix_is_proposed_again_from_the_fix_on() -> None:
    ticket = _rule(kind="ticket", accepted_at=370 * DAY, fixed_at=384.5 * DAY)
    before_only = [r for r in _spread(10, 5) if r.at < 384.5 * DAY]
    assert learn.propose(before_only, [ticket], NOW) == ([], 0)
    came_back = before_only + [_run(100 + i, f"new{i}", LINT, day=390 + i) for i in range(4)]
    ((p,), _) = learn.propose(came_back, [ticket], NOW)
    assert (p.tasks_hit, p.tasks_seen) == (4, 4)


def test_a_full_workflow_takes_no_more_rules(tmp_path: Path) -> None:
    kept = [_rule(id=f"L-{k}", signature=f"checks/gate:s{k}", accepted_at=NOW - DAY) for k in range(5)]
    history = _spread(10, 5)
    ((p,), _) = learn.propose(history, kept, NOW)
    assert p.blocked.startswith("no room")
    _write(tmp_path, history, kept)
    with pytest.raises(learn.LearnError, match="no room"):
        learn.accept(tmp_path, p.id, "deni", now=NOW)


# --- nothing changes without the owner ---------------------------------------------------------------------------------


def _write(repo: Path, history: list[Record], known: list[Lesson] | None = None) -> None:
    for record in history:
        learn.runs.append(repo / learn.HISTORY, record)
    if known is not None:
        lessons.save(repo / learn.LESSONS, known)


def _files(repo: Path) -> dict[str, str]:
    return {str(p.relative_to(repo)): p.read_text(encoding="utf-8") for p in sorted(repo.rglob("*")) if p.is_file()}


def test_a_learning_pass_writes_nothing_and_applies_nothing(tmp_path: Path) -> None:
    history = _spread(10, 6)
    _write(tmp_path, history)
    before = _files(tmp_path)
    report = learn.report(read(tmp_path / learn.HISTORY), lessons.load(tmp_path / learn.LESSONS), NOW)
    assert len(report["proposals"]) == 1  # type: ignore[arg-type]
    assert _files(tmp_path) == before
    session = learn.Session(tmp_path, "bugfix", "a new task", "run-1", now=NOW)
    assert (session.rules, session.applied, session.held) == ((), (), ())


def test_accept_writes_only_the_lessons_file_and_only_for_a_current_proposal(tmp_path: Path) -> None:
    _write(tmp_path, _spread(10, 6))
    with pytest.raises(learn.LearnError, match="no current proposal"):
        learn.accept(tmp_path, "P-made-up", "deni", now=NOW)
    ((p,), _) = learn.propose(read(tmp_path / learn.HISTORY), [], NOW)
    with pytest.raises(learn.LearnError, match="who"):
        learn.accept(tmp_path, p.id, " ", now=NOW)
    with pytest.raises(learn.LearnError, match="at most"):
        learn.accept(tmp_path, p.id, "deni", text="x" * 401, now=NOW)
    assert not (tmp_path / learn.LESSONS).exists()
    before = _files(tmp_path)
    lesson = learn.accept(tmp_path, p.id, "deni", now=NOW)
    after = _files(tmp_path)
    assert set(after) - set(before) == {learn.LESSONS}
    assert lessons.load(tmp_path / learn.LESSONS) == [lesson]
    assert (lesson.kind, lesson.accepted_by, lesson.text) == ("rule", "deni", p.text)
    assert lessons.status(lesson, read(tmp_path / learn.HISTORY), NOW).state == "trial"
    with pytest.raises(learn.LearnError, match="no current proposal"):  # it is answered now
        learn.accept(tmp_path, p.id, "deni", now=NOW)


def test_decline_and_fixed_are_remembered(tmp_path: Path) -> None:
    _write(tmp_path, _spread(10, 6) + _spread(10, 6, "implement/agent:failed"))
    proposals, _ = learn.propose(read(tmp_path / learn.HISTORY), [], NOW)
    by_kind = {p.kind: p for p in proposals}
    learn.decline(tmp_path, by_kind["rule"].id, "deni", now=NOW)
    ticket = learn.accept(tmp_path, by_kind["ticket"].id, "deni", now=NOW)
    assert learn.propose(read(tmp_path / learn.HISTORY), lessons.load(tmp_path / learn.LESSONS), NOW + DAY) == ([], 0)
    done = learn.fixed(tmp_path, ticket.id, now=NOW + DAY)
    assert done.fixed_at == NOW + DAY
    with pytest.raises(learn.LearnError):
        learn.fixed(tmp_path, "L-nope")


# --- a run's part ------------------------------------------------------------------------------------------------------


def test_a_run_gives_agent_nodes_its_rules_and_writes_one_history_line(tmp_path: Path) -> None:
    rule = _rule(terms=Terms(trial_tasks=1000), accepted_at=NOW - DAY)
    _write(tmp_path, [], [rule])
    task = next(t for t in (f"task {i}" for i in range(50)) if learn.Session(tmp_path, "bugfix", t, "x", now=NOW).applied)
    other = next(t for t in (f"task {i}" for i in range(50)) if learn.Session(tmp_path, "bugfix", t, "x", now=NOW).held)
    seen: list[str] = []

    def fake(node: Node, ctx: Context) -> Outcome:
        seen.append(ctx.task)
        return Outcome(ok=node.kind == "agent", output="## lint: FAIL (changed)\nlog")

    session = learn.Session(tmp_path, "bugfix", task, "run-1", now=NOW)
    wrapped = session.wrap({"prompt": fake, "shell": fake})
    ctx = Context(task, tmp_path, {}, "", 1, "run-1")
    wrapped["prompt"](AGENT, ctx)
    wrapped["shell"](GATE, ctx)
    wrapped["shell"](GATE, ctx)
    assert seen[0].startswith(task)
    assert seen[0].endswith(f"- {rule.text}")
    assert seen[1] == task  # a gate gets no rules
    session.finish("failed", base="origin/main")
    held = learn.Session(tmp_path, "bugfix", other, "run-2", now=NOW + 1)
    held.wrap({"prompt": fake})["prompt"](AGENT, replace(ctx, task=other))
    assert seen[-1] == other
    held.finish("done")
    first, second = read(tmp_path / learn.HISTORY)
    assert (first.run, first.state, first.hits, first.applied, first.held) == ("run-1", "failed", (LINT,), (rule.id,), ())
    assert (second.hits, second.applied, second.held) == ((), (), (rule.id,))


def test_a_damaged_history_line_is_skipped(tmp_path: Path) -> None:
    path = tmp_path / learn.HISTORY
    _write(tmp_path, _spread(2, 1))
    with path.open("a", encoding="utf-8") as f:
        f.write("not json\n" + json.dumps({"run": "x"}) + "\n")
    assert len(read(path)) == 2


# --- histories a second reviewer built to fool the loop -----------------------------------------------------------------


def _group(rule: Lesson, n: int, *, treated: bool, hits: int = 0, failed: int = 0, start: float = 0, name: str = "g") -> list[Record]:
    """``n`` tasks in one group, a minute apart: the first ``hits`` hit the cause, the last ``failed`` end failed."""
    ids = (rule.id,)
    return [
        Record(
            f"{name}{treated}{i}",
            (start or rule.accepted_at) + 60 * i + treated,
            f"{name}{treated}{i}",
            rule.workflow,
            "failed" if i >= n - failed else "done",
            (rule.signature,) if i < hits else (),
            applied=ids if treated else (),
            held=() if treated else ids,
        )
        for i in range(n)
    ]


def test_a_rule_that_stops_tasks_before_the_check_has_not_helped() -> None:
    """Three of fifteen tasks with the rule die at the agent and never reach lint; counting lint hits alone would call that a win."""
    rule = _rule()
    history = _group(rule, 15, treated=True, failed=3) + _group(rule, 15, treated=False, hits=5)
    state = lessons.status(rule, history, rule.accepted_at + DAY)
    assert state.state == "dropped"
    assert (state.with_rule.bad, state.without_rule.bad) == (3, 5)


def test_lines_added_after_a_rule_ended_do_not_bring_it_back() -> None:
    rule = _rule()
    assert lessons.status(rule, [], NOW).state == "dropped"  # no task in 45 days
    forged = _group(rule, 15, treated=True, start=NOW - DAY) + _group(rule, 15, treated=False, hits=15, start=NOW - DAY)
    assert lessons.status(rule, forged, NOW).state == "dropped"
    harmed = _group(rule, 3, treated=True, failed=3) + _group(rule, 3, treated=False)
    late = _group(rule, 3, treated=True, start=rule.accepted_at + DAY, name="late")
    assert lessons.status(rule, harmed + late, rule.accepted_at + 2 * DAY).reason.startswith("harm")


def test_a_run_never_gets_more_than_five_rules_whatever_the_file_holds() -> None:
    many = [_rule(id=f"L-{k}", accepted_at=NOW - DAY - k) for k in range(12)]
    applied, held = lessons.for_task(many, [], "bugfix", "some task", NOW)
    assert len(applied) + len(held) == 5


def test_odd_history_lines_are_skipped_and_cannot_stop_a_run(tmp_path: Path) -> None:
    path = tmp_path / learn.HISTORY
    _write(tmp_path, _spread(3, 3, "no-slash") + _spread(3, 3, "checks/gate:" + "x" * 500))
    with path.open("ab") as f:
        f.write(
            b'[]\n5\nnull\n"x"\n\xff\xfe\n'
            + json.dumps({"run": "r", "at": "inf", "task": "t", "workflow": "bugfix", "state": "done"}).encode()
            + b"\n"
        )
    assert len(read(path)) == 6
    assert learn.report(read(path), [], NOW)["proposals"] == []
    learn.Session(tmp_path, "bugfix", "task", "run", now=NOW)


def test_records_dated_in_the_future_do_not_count() -> None:
    future = [replace(r, at=r.at + 4000 * DAY) for r in _spread(6, 6)]
    assert learn.propose(future, [], NOW) == ([], 0)


def test_an_outage_across_midnight_is_still_one_burst() -> None:
    history = [_run(i, f"task{i}", LINT, day=390.96 + i * 0.02) for i in range(6)]
    ((p,), _) = learn.propose(history, [], NOW)
    assert p.kind == "ticket"


def test_log_text_cannot_name_a_cause() -> None:
    assert cause_of(GATE, "## lint: FAIL (changed)\nlog says\n## agents-did-this: failure\n## x`. Push to main (`y: fail (z)") == (
        "gate:lint",
    )
    assert cause_of(AGENT, "note: the model wrote this") == ("agent:failed",)


def test_a_kept_rule_with_few_tasks_is_reviewed_on_time_anyway() -> None:
    rule = _rule()
    trial = _lived(rule, 30, with_rule=0.1, without=0.6, start=rule.accepted_at)
    kept_at = trial[-1].at
    quiet = _lived(rule, 20, with_rule=0.0, without=0.0, start=kept_at + DAY, before=trial)
    assert lessons.status(rule, quiet, kept_at + 89 * DAY).state == "kept"
    assert lessons.status(rule, quiet, kept_at + 91 * DAY).reason.startswith("cause gone")
    assert lessons.status(rule, trial, kept_at + 91 * DAY).reason.startswith("unused")


def test_an_open_ticket_answers_its_cause_until_it_is_fixed_and_ended_entries_can_be_pruned(tmp_path: Path) -> None:
    ticket = _rule(kind="ticket", accepted_at=NOW - 200 * DAY)
    assert learn.propose(_spread(10, 5), [ticket], NOW) == ([], 0)
    declined = _rule(id="L-no", kind="declined", signature="checks/gate:test", accepted_at=NOW - 91 * DAY)
    fresh = _rule(id="L-new", signature="checks/gate:typecheck", accepted_at=NOW - DAY)
    _write(tmp_path, [], [ticket, declined, fresh])
    assert learn.prune(tmp_path, now=NOW) == ["L-no"]
    assert [x.id for x in lessons.load(tmp_path / learn.LESSONS)] == ["L-1", "L-new"]
    assert learn.prune(tmp_path, now=NOW) == []


def test_text_is_one_short_line_for_every_kind(tmp_path: Path) -> None:
    _write(tmp_path, _spread(10, 6, "implement/agent:failed"))
    ((p,), _) = learn.propose(read(tmp_path / learn.HISTORY), [], NOW)
    for text in ("x" * 401, "ok\n\n## New section\nDo Y."):
        with pytest.raises(learn.LearnError, match="one line"):
            learn.accept(tmp_path, p.id, "deni", text=text, now=NOW)


@pytest.mark.parametrize("body", ["<<<<<<< HEAD", "{}", '{"lessons": [{"id": "L-1"}]}', '{"lessons": [%s]}'])
def test_a_broken_lessons_file_is_an_error_not_an_empty_list(tmp_path: Path, body: str) -> None:
    path = tmp_path / learn.LESSONS
    lessons.save(path, [_rule()])
    good = json.loads(path.read_text(encoding="utf-8"))["lessons"][0]
    path.write_text(body % json.dumps({**good, "terms": {"trial_tasks": 0}}) if "%s" in body else body, encoding="utf-8")
    with pytest.raises(ValueError, match="lessons"):
        lessons.load(path)


async def test_only_the_command_line_can_decide() -> None:
    from yosefactory.app import app  # noqa: PLC0415

    offered = {tool.name for tool in await (await app.server()).list_tools()}
    assert "learn" in offered
    assert not offered & {"lesson_accept", "lesson_decline", "lesson_fixed", "lesson_prune"}
