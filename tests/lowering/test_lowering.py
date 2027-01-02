from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory import lowering
from yosefactory.flow import receipts
from yosefactory.lowering import report
from yosefactory.prior import lowered_note
from yosefactory.verify import GATE, GateResult, VerifyError, VerifyOptions, git_command, snapshot_tree, verify

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

CONSTRUCTS = ".config/constructs.json"
FLOOR = ".config/rule-floor.json"
TESTS = "tests/test_a.py"
OLD_TESTS = "import pytest\n\n\n@pytest.mark.xfail\ndef test_one():\n    assert True\n\n\ndef test_two():\n    assert True\n"
FIXED_TESTS = OLD_TESTS.replace("@pytest.mark.xfail\n", "")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-c", "user.name=t", "-c", "user.email=t@t", *args), cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def _write(repo: Path, name: str, text: str) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")


def _record(repo: Path, name: str, counts: dict[str, int]) -> None:
    _write(repo, name, json.dumps(counts, indent=2, sort_keys=True) + "\n")


def _repo(tmp_path: Path) -> tuple[Path, str]:
    _git(tmp_path, "init", "-q", ".")
    _record(tmp_path, CONSTRUCTS, {f"test-xfail {TESTS}": 1, "broad-except src/old.py": 2})
    _record(tmp_path, FLOOR, {"ruff:E501 src/mod.py": 3})
    _record(tmp_path, ".config/escapes.json", {})
    _write(tmp_path, TESTS, OLD_TESTS)
    _write(tmp_path, "src/mod.py", "x = 1\n")
    _write(tmp_path, "src/old.py", "y = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path, _git(tmp_path, "rev-parse", "HEAD")


def _agent(repo: Path, edit: Callable[[Path], None]) -> None:
    edit(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "agent")


def _tool(repo: Path, edit: Callable[[Path], None], code: int = 0) -> Callable[[tuple[str, ...]], int | None]:
    def run(argv: tuple[str, ...]) -> int | None:
        assert argv == lowering.COMMAND
        edit(repo)
        return code

    return run


def _apply(repo: Path, base: str, run: Callable[[tuple[str, ...]], int | None]) -> lowering.Held:
    return lowering.apply(repo, base=base, run=run, git=git_command, snapshot=lambda: snapshot_tree(repo))


def _rename(old: Path, new: Path) -> None:
    old.rename(new)


def _fix_xfail(repo: Path) -> None:
    _write(repo, TESTS, FIXED_TESTS)


def _lower_xfail(repo: Path) -> None:
    _record(repo, CONSTRUCTS, {"broad-except src/old.py": 2})


def _refused(repo: Path, base: str, run: Callable[[tuple[str, ...]], int | None]) -> lowering.LoweringError:
    before = {name: (repo / name).read_bytes() for name in lowering.RECORDS}
    with pytest.raises(lowering.LoweringError) as raised:
        _apply(repo, base, run)
    assert {name: (repo / name).read_bytes() for name in lowering.RECORDS} == before, "the records are put back"
    return raised.value


def test_a_really_fixed_problem_lowers_its_record_and_is_committed_by_the_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path)
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "someone-else")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "else@example.test")
    _agent(repo, _fix_xfail)
    held = _apply(repo, base, _tool(repo, _lower_xfail))
    assert [(e.record, e.key, e.before, e.after) for e in held.entries] == [(CONSTRUCTS, f"test-xfail {TESTS}", 1, None)]
    head = held.commit()
    assert _git(repo, "rev-parse", "HEAD") == head
    factory = "yose-factory <factory@yose.invalid>"
    assert _git(repo, "log", "-1", "--format=%an <%ae> / %cn <%ce>") == f"{factory} / {factory}"
    assert f"test-xfail {TESTS}: 1 -> removed" in _git(repo, "log", "-1", "--format=%B")
    assert _git(repo, "diff", "--name-only", "HEAD~1", "HEAD") == CONSTRUCTS
    assert _git(repo, "status", "--porcelain") == ""


def test_a_count_may_fall_without_going_away(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, "src/old.py", "y = 2\n"))
    held = _apply(repo, base, _tool(repo, lambda r: _record(r, CONSTRUCTS, {f"test-xfail {TESTS}": 1, "broad-except src/old.py": 1})))
    assert [(e.key, e.before, e.after) for e in held.entries] == [("broad-except src/old.py", 2, 1)]


def test_nothing_to_lower_is_no_commit(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, "src/old.py", "y = 2\n"))
    assert _apply(repo, base, _tool(repo, lambda _r: None)).entries == ()


def test_reverting_puts_the_records_back(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    held = _apply(repo, base, _tool(repo, _lower_xfail))
    held.revert()
    assert _git(repo, "status", "--porcelain") == ""


def test_a_deleted_test_is_not_a_fix(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, "def test_two():\n    assert True\n"))
    refusal = _refused(repo, base, _tool(repo, _lower_xfail))
    assert "test_one" in refusal.reason
    assert refusal.retry


def test_a_renamed_test_is_not_a_fix(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, FIXED_TESTS.replace("test_one", "test_uno")))
    assert "test_one" in _refused(repo, base, _tool(repo, _lower_xfail)).reason


def test_a_test_moved_into_a_class_is_not_a_fix(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(
        repo,
        lambda r: _write(r, TESTS, "class TestX:\n    def test_one(self):\n        assert True\n\n\ndef test_two():\n    assert True\n"),
    )
    assert "test_one" in _refused(repo, base, _tool(repo, _lower_xfail)).reason


def test_a_deleted_test_file_is_not_a_fix(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: (r / TESTS).unlink())
    refusal = _refused(repo, base, _tool(repo, _lower_xfail))
    assert "gone" in refusal.reason
    assert refusal.retry


def test_a_moved_file_is_not_a_fix(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _rename(r / TESTS, r / "tests/test_b.py"))

    def moved(r: Path) -> None:
        _record(r, CONSTRUCTS, {"broad-except src/old.py": 2, "test-xfail tests/test_b.py": 1})

    assert "new entry" in _refused(repo, base, _tool(repo, moved)).reason


def test_a_deleted_source_file_is_not_a_fix(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: (r / "src/old.py").unlink())
    assert "gone" in _refused(repo, base, _tool(repo, lambda r: _record(r, CONSTRUCTS, {f"test-xfail {TESTS}": 1}))).reason


@pytest.mark.parametrize(
    ("counts", "why"),
    [
        ({"broad-except src/old.py": 3, f"test-xfail {TESTS}": 1}, "rose"),
        ({"broad-except src/old.py": 2, f"test-xfail {TESTS}": 1, "test-skip tests/test_a.py": 1}, "new entry"),
        ({"broad-except src/old.py": True}, "not a count"),
        ({"broad-except src/old.py": -1}, "not a count"),
        ({"broad-except src/old.py": 1.5}, "not a count"),
        ({"nospace": 1}, "not a count"),
    ],
)
def test_nothing_may_rise_or_be_added_or_be_malformed(tmp_path: Path, counts: dict[str, object], why: str) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    refusal = _refused(repo, base, _tool(repo, lambda r: _write(r, CONSTRUCTS, json.dumps(counts))))
    assert why in refusal.reason
    assert not refusal.retry


def test_a_skip_swapped_in_for_the_xfail_is_refused_as_a_new_count(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, OLD_TESTS.replace("xfail", "skip")))

    def both(r: Path) -> None:
        _record(r, CONSTRUCTS, {"broad-except src/old.py": 2, f"test-skip {TESTS}": 1})

    assert "new entry" in _refused(repo, base, _tool(repo, both)).reason


def test_a_duplicate_key_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    text = '{"broad-except src/old.py": 2, "broad-except src/old.py": 0}'
    assert "twice" in _refused(repo, base, _tool(repo, lambda r: _write(r, CONSTRUCTS, text))).reason


def test_a_stale_count_in_a_file_this_change_did_not_touch_is_the_owners(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)

    def untouched(r: Path) -> None:
        _record(r, CONSTRUCTS, {f"test-xfail {TESTS}": 1})

    refusal = _refused(repo, base, _tool(repo, untouched))
    assert "did not touch src/old.py" in refusal.reason
    assert not refusal.retry


def test_a_faked_tool_that_zeroes_everything_lowers_nothing_it_cannot_corroborate(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, "src/mod.py", "x = 2\n"))

    def zero(r: Path) -> None:
        _record(r, CONSTRUCTS, {})
        _record(r, FLOOR, {})

    assert "did not touch" in _refused(repo, base, _tool(repo, zero)).reason


def test_a_tool_that_changes_anything_but_the_records_is_refused_and_undone(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)

    def meddle(r: Path) -> None:
        _lower_xfail(r)
        _write(r, "src/mod.py", "x = 3\n")
        _write(r, "src/new.py", "z = 1\n")

    refusal = _refused(repo, base, _tool(repo, meddle))
    assert "src/mod.py" in refusal.reason
    assert _git(repo, "status", "--porcelain") == ""


def test_a_tool_that_fails_or_times_out_lowers_nothing(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    assert "exit 1" in _refused(repo, base, _tool(repo, _lower_xfail, code=1)).reason
    assert "past its limit" in _refused(repo, base, lambda argv: (_lower_xfail(repo), None)[1]).reason


def test_records_cannot_be_created_or_deleted_by_the_tool(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    assert "created or deleted" in _refused(repo, base, _tool(repo, lambda r: (r / ".config/escapes.json").unlink())).reason
    assert "created or deleted" in _refused(repo, base, _tool(repo, lambda r: (r / FLOOR).unlink())).reason


def test_a_record_edited_before_the_lowering_is_the_owners(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    _record(repo, FLOOR, {"ruff:E501 src/mod.py": 1})
    with pytest.raises(lowering.LoweringError, match=r"differs from the base"):
        _apply(repo, base, _tool(repo, lambda r: _record(r, FLOOR, {})))


def test_a_linked_record_is_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    (repo / FLOOR).unlink()
    (repo / FLOOR).symlink_to("rule-floor-real.json")
    with pytest.raises(lowering.LoweringError, match="link"):
        _apply(repo, base, _tool(repo, lambda _r: None))


def test_a_lowered_lint_count_in_a_touched_file_is_accepted(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, "src/mod.py", "x = 2\n"))
    held = _apply(repo, base, _tool(repo, lambda r: _record(r, FLOOR, {"ruff:E501 src/mod.py": 1})))
    assert [(e.record, e.before, e.after) for e in held.entries] == [(FLOOR, 3, 1)]


def test_test_names_see_classes_and_async_and_ignore_broken_source() -> None:
    names = lowering.test_names("class T:\n    def test_a(self): ...\n\nasync def test_b(): ...\ndef helper(): ...\n")
    assert names == {"T.test_a", "test_b"}
    assert lowering.test_names("def (") == frozenset()


def _passing_gate(repo: Path, calls: list[tuple[str, ...]], lower: Callable[[Path], None]) -> Callable[[tuple[str, ...], Path], int]:
    def spawn(argv: tuple[str, ...], cwd: Path) -> int:
        calls.append(argv)
        if argv == lowering.COMMAND:
            lower(cwd)
            return 0
        assert argv == GATE
        folder = repo / ".git" / "gate-logs"
        folder.mkdir(exist_ok=True)
        step = {"step": "test", "status": "pass", "why": "ran", "seconds": 1, "log": ""}
        text = json.dumps({"run": "r", "state": "ok", "seconds": 1, "steps": {"test": step}, "started": "2999-01-01T00:00:00+0000"})
        (folder / "summary.json").write_text(text, encoding="utf-8")
        return 0

    return spawn


def test_a_passing_gate_commits_the_lowering_and_hands_on_the_new_head(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    before = _git(repo, "rev-parse", "HEAD")
    calls: list[tuple[str, ...]] = []
    result = verify(repo, VerifyOptions(base=base, spawn=_passing_gate(repo, calls, _lower_xfail), lower=True))
    assert result.ok
    assert calls == [lowering.COMMAND, GATE]
    assert result.head == _git(repo, "rev-parse", "HEAD") != before
    assert [e.key for e in result.lowered] == [f"test-xfail {TESTS}"]
    assert _git(repo, "status", "--porcelain") == ""


def test_a_failing_gate_leaves_the_records_as_they_were(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, _fix_xfail)
    spawn = _passing_gate(repo, [], _lower_xfail)

    def failing(argv: tuple[str, ...], cwd: Path) -> int:
        code = spawn(argv, cwd)
        if argv == GATE:
            (repo / ".git/gate-logs/summary.json").write_text(
                json.dumps(
                    {
                        "run": "r",
                        "state": "FAIL",
                        "seconds": 1,
                        "steps": {"t": {"step": "t", "status": "fail"}},
                        "started": "2999-01-01T00:00:00+0000",
                    }
                ),
                encoding="utf-8",
            )
            return 1
        return code

    head = _git(repo, "rev-parse", "HEAD")
    assert not verify(repo, VerifyOptions(base=base, spawn=failing, lower=True)).ok
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "status", "--porcelain") == ""


def test_a_refusal_stops_the_gate_and_says_why(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    _agent(repo, lambda r: _write(r, TESTS, "def test_two():\n    assert True\n"))
    calls: list[tuple[str, ...]] = []
    with pytest.raises(VerifyError, match=r"recorded counts: .*test_one") as raised:
        verify(repo, VerifyOptions(base=base, spawn=_passing_gate(repo, calls, _lower_xfail), lower=True))
    assert calls == [lowering.COMMAND]
    assert not raised.value.final


def test_the_new_head_is_given_as_the_verified_receipt() -> None:

    sha = "a" * 40
    note = lowered_note(GateResult("r", "ok", 1, (), lowered=(lowering.Lowered(CONSTRUCTS, "x y", 1, None),), head=sha))
    plan = compile_plan(
        load("schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n  - {id: checks, kind: gate, exec: shell, argv: [just, check]}\n")
    )
    assert receipts(plan, {"checks": "ok" + note}) == {"verified": sha}


def _sources(old: dict[str, bytes | None], new: dict[str, bytes | None]) -> Callable[[str], tuple[bytes | None, bytes | None]]:
    return lambda name: (old.get(name), new.get(name))


def test_the_pull_request_text_lists_what_fell_and_flags_anything_else() -> None:
    two, one = b'{"a src/x.py": 2}', b'{"a src/x.py": 1}'
    assert report.section(_sources({CONSTRUCTS: two}, {CONSTRUCTS: two})) == ""
    text = report.section(_sources({CONSTRUCTS: two}, {CONSTRUCTS: one}))
    assert f"{CONSTRUCTS}: a src/x.py: 2 -> 1" in text
    raised = report.section(_sources({FLOOR: one}, {FLOOR: two}))
    assert "NOT AS A PLAIN LOWERING" in raised
    assert "CREATED OR DELETED" in report.section(_sources({FLOOR: one}, {}))
