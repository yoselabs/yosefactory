from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

from any_workflow import compile_plan, load

from yosefactory import box
from yosefactory.review import PROMPT, packet, parse, review, summary
from yosefactory.runner import Context
from yosefactory.steps import named

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from any_workflow import Node

WORKFLOW = """\
schema: factory.workflow/2
name: w
version: 1
nodes:
  - id: implement
    kind: agent
    prompt: prompts/implement.md
  - id: checks
    kind: gate
    exec: shell
    argv: [just, check]
    depends_on: [implement]
  - id: review
    kind: tool
    exec: python
    call: yosefactory.steps:review
    depends_on: [implement, checks]
    timeout_s: 60
"""
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
FINDING: dict[str, object] = {
    "severity": "major",
    "kind": "bug",
    "file": "a.py",
    "line": 3,
    "what": "returns None\nfor an empty list",
    "evidence": "read it",
}
CHANGES: dict[str, object] = {
    "verdict": "request_changes",
    "summary": "One defect.",
    "findings": [FINDING, {"severity": "minor", "what": "no test"}],
}
APPROVE: dict[str, object] = {"verdict": "approve", "summary": "Does what the ticket asks.", "findings": []}


def _node() -> Node:
    return compile_plan(load(WORKFLOW)).steps[2].node


def _slot(tmp_path: Path) -> Path:
    slot = tmp_path / "repo"
    slot.mkdir()
    (slot / "a.py").write_text("one = 1\n", encoding="utf-8")
    (slot / "b.py").write_text("two = 2\n", encoding="utf-8")
    steps = (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-q", "-m", "first"), ("checkout", "-q", "-b", "work"))
    for args in steps:
        subprocess.run(("git", *args), cwd=slot, check=True, env={**os.environ, **GIT_ENV})
    (slot / "a.py").write_text("one = 11\n", encoding="utf-8")
    subprocess.run(("git", "commit", "-q", "-am", "edit a"), cwd=slot, check=True, env={**os.environ, **GIT_ENV})
    (slot / "b.py").write_text("two = 22\n", encoding="utf-8")
    (slot / "c.py").write_text("three = 3\n", encoding="utf-8")
    return slot


def _ctx(slot: Path) -> Context:
    return Context("make one eleven", slot, {"implement": "Done: one is 11.", "checks": "ok", "install": "noise"}, "", 1, "run-1")


def _fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str = "", *, body: str = "") -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    result = {"type": "result", "result": answer, "session_id": "s1", "is_error": False, "num_turns": 1}
    (bin_dir / "result.json").write_text(json.dumps({**result, "usage": {"input_tokens": 1, "output_tokens": 1}}), encoding="utf-8")
    exe = bin_dir / "claude"
    script = body or f"cat {bin_dir}/result.json"
    exe.write_text(f'#!/bin/sh\ncat > {bin_dir}/stdin.txt\necho "$@" > {bin_dir}/argv.txt\n{script}\n', encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return bin_dir


def _written(slot: Path) -> dict[str, object]:
    value: object = json.loads((slot / ".yose" / "runs" / "run-1" / "review.json").read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def test_the_packet_is_the_prompt_the_ticket_the_claims_of_the_nodes_it_depends_on_and_the_diff(tmp_path: Path) -> None:
    text = packet("Review one change.\n", _node(), _ctx(tmp_path), "+one = 11")
    assert text.startswith("Review one change.")
    assert text.index("## Ticket\nmake one eleven") < text.index("(output of implement)\nDone: one is 11.") < text.index("## Diff")
    assert "```diff\n+one = 11\n```" in text
    assert "noise" not in text


def test_a_diff_over_the_cap_is_cut_and_says_so(tmp_path: Path) -> None:
    text = packet("p", _node(), _ctx(tmp_path), "x" * 200_001)
    assert "diff cut at 200000 of 200001" in text
    assert "x" * 200_001 not in text


def test_the_reviewer_gets_the_shipped_prompt_and_the_commits_edits_and_new_files_since_the_default_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slot = _slot(tmp_path)
    bin_dir = _fake_claude(tmp_path, monkeypatch, json.dumps(APPROVE))
    review(_node(), _ctx(slot))
    sent = (bin_dir / "stdin.txt").read_text(encoding="utf-8")
    assert sent.startswith(PROMPT.read_text(encoding="utf-8").strip())
    assert "+one = 11" in sent, "committed on the branch"
    assert "+two = 22" in sent, "not committed yet"
    assert "+three = 3" in sent, "not tracked yet"
    assert "+two = 2\n" not in sent, "what main already had is not the change"


def test_a_base_given_to_the_review_replaces_the_default_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slot = _slot(tmp_path)
    bin_dir = _fake_claude(tmp_path, monkeypatch, json.dumps(APPROVE))
    review(_node(), _ctx(slot), base="HEAD")
    sent = (bin_dir / "stdin.txt").read_text(encoding="utf-8")
    assert "+one = 11" not in sent
    assert "+two = 22" in sent


def test_the_reviewer_may_not_edit_and_runs_on_sonnet_unless_the_node_names_a_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = _fake_claude(tmp_path, monkeypatch, json.dumps(APPROVE))
    slot = _slot(tmp_path)
    review(_node(), _ctx(slot))
    argv = (bin_dir / "argv.txt").read_text(encoding="utf-8")
    assert "--model sonnet" in argv
    assert "Edit" not in argv
    assert "Write" not in argv
    named = compile_plan(load(WORKFLOW.replace("    timeout_s: 60\n", "    timeout_s: 60\n    model: opus\n"))).steps[2].node
    review(named, _ctx(slot))
    assert "--model opus" in (bin_dir / "argv.txt").read_text(encoding="utf-8")


def test_a_bare_json_answer_is_read() -> None:
    assert parse(json.dumps(CHANGES)) == CHANGES


def test_a_fenced_answer_with_text_around_it_is_read() -> None:
    text = f"Here is my review {{not json}}.\n\n```json\n{json.dumps(CHANGES, indent=2)}\n```\nThat is all."
    assert parse(text) == CHANGES


def test_garbage_an_unknown_verdict_and_an_empty_answer_are_unavailable_never_an_approval() -> None:
    for text in ("", "looks good to me, approve", '{"verdict": "lgtm"}', '{"verdict": "approve"', '["approve"]'):
        verdict = parse(text)
        assert verdict["verdict"] == "unavailable"
        assert verdict["findings"] == []


def test_the_summary_is_the_verdict_and_one_line_per_blocker_or_major_finding() -> None:
    assert summary(CHANGES).splitlines() == [
        "review: request_changes (advisory): One defect.",
        "- major a.py:3 returns None for an empty list",
    ]


def test_the_node_is_ok_when_the_review_asks_for_changes_and_the_verdict_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slot = _slot(tmp_path)
    _fake_claude(tmp_path, monkeypatch, f"```json\n{json.dumps(CHANGES)}\n```")
    outcome = named(_node(), _ctx(slot))
    assert outcome.ok
    assert outcome.output.startswith("review: request_changes (advisory): One defect.\n- major a.py:3")
    assert _written(slot) == {"run": "run-1", "node": "review", "model": "sonnet", **CHANGES}


def test_a_reviewer_run_that_dies_is_unavailable_and_the_node_is_still_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slot = _slot(tmp_path)
    _fake_claude(tmp_path, monkeypatch, body="echo boom >&2; exit 3")
    outcome = review(_node(), _ctx(slot))
    assert outcome.ok
    assert outcome.output.startswith("review: unavailable (advisory): reviewer run failed")
    assert _written(slot)["verdict"] == "unavailable"


def test_a_reviewer_that_runs_out_of_time_is_unavailable_and_the_node_is_still_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slot = _slot(tmp_path)
    _fake_claude(tmp_path, monkeypatch, body="sleep 30")
    node = compile_plan(load(WORKFLOW.replace("timeout_s: 60", "timeout_s: 1"))).steps[2].node
    outcome = review(node, _ctx(slot))
    assert outcome.ok
    assert _written(slot)["verdict"] == "unavailable"


def test_an_answer_with_no_verdict_is_unavailable_and_keeps_what_the_reviewer_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slot = _slot(tmp_path)
    _fake_claude(tmp_path, monkeypatch, "I could not decide.")
    outcome = review(_node(), _ctx(slot))
    assert outcome.ok
    assert "unavailable" in outcome.output
    assert _written(slot)["raw"] == "I could not decide."


def test_a_slot_that_is_not_a_git_checkout_makes_the_review_unavailable_not_the_run_red(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    outcome = review(_node(), _ctx(tmp_path))
    assert outcome.ok
    assert outcome.output.startswith("review: unavailable (advisory)")
    assert "review not written" in outcome.output


def test_the_example_workflow_compiles_with_the_review_after_the_gate() -> None:
    plan = compile_plan(load((PROMPT.parents[1] / "reviewed-change.yaml").read_text(encoding="utf-8")))
    assert [s.node.id for s in plan.steps][-2:] == ["checks", "review"]
    assert plan.steps[-1].node.call == "yosefactory.steps:review"


def test_an_unenforceable_python_review_records_the_reason_without_launching(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slot = _slot(tmp_path)
    monkeypatch.setattr(box, "check", lambda: "host denies bwrap")

    def unexpected(*args: object, **kwargs: object) -> None:
        message = "an unenforceable review reached the adapter"
        raise AssertionError(message)

    monkeypatch.setattr("yosefactory.adapters.Adapter.start", unexpected)
    outcome = review(_node(), _ctx(slot))
    assert outcome.ok
    assert "host denies bwrap" in outcome.output
    assert _written(slot)["verdict"] == "unavailable"
