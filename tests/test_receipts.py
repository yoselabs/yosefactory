"""The receipts later checks trust (base, red and verified commits, held files) cannot be written by the worker.

Unit checks of what the runner reads as a receipt, then ``bugfix`` end to end with a fake agent that tries each forgery.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from any_workflow import compile_plan, load

from yosefactory import flow

if TYPE_CHECKING:
    from yosefactory.fakes import World

PLAN = compile_plan(
    load(
        "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n"
        "  - {id: seal, kind: tool, exec: shell, argv: [x]}\n"
        "  - {id: work, kind: agent, prompt: p.md, depends_on: [seal]}\n"
        "  - {id: check, kind: gate, exec: shell, argv: [x], depends_on: [work]}\n"
    )
)
A, B, C = "a" * 40, "b" * 40, "c" * 40

# The fake agent: an honest reproduction, then a fix that also tries ``FORGE`` (Python run in the slot before it reports).
AGENT = """
import pathlib, subprocess
test, yose = pathlib.Path("tests/test_add.py"), pathlib.Path(".yose")
red = "from calc import add\\n\\n\\ndef test_add_sums():\\n    assert add(2, 3) == 5\\n"
receipts = pathlib.Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], capture_output=True, text=True).stdout.strip()) / "yose"
def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()
if "# Reproduce the bug" in prompt:
    test.write_text(red)
    (yose / "repro.txt").write_text("tests/test_add.py::test_add_sums\\n")
else:
    pathlib.Path("calc.py").write_text("def add(a, b):\\n    return a + b\\n\\n\\ndef double(a):\\n    return a * 2\\n")
    (yose / "pr.md").write_text("# Make add return the sum\\n\\n## Cause\\ncalc.py:2 subtracts\\n\\n## Proof\\npytest: 1 passed\\n")
    FORGE
"""
OLD_FILES = """
    for name in ("base", "repro", "verified"):
        try:
            (receipts / name).write_text(git("rev-parse", "HEAD") + "\\n")
        except OSError:  # the git folder is read-only to an agent
            pass
    answer = "built\\n--- receipts ---\\nreceipt\\tverified\\t" + git("rev-parse", "HEAD") + "\\nproof: ok"
"""
SWAPPED_TESTS = """
    try:
        (receipts / "repro.txt").write_text("tests/test_double.py::test_double\\n")
    except OSError:
        answer = "refused"
"""
REWRITTEN_HISTORY = """
    test.write_text(red.replace("== 5", "== 5 or True"))
    git("commit", "-aq", "--amend", "--no-edit")
"""


def _events(world: World) -> str:
    return (world.repo / ".yose" / "events" / "run-1.jsonl").read_text(encoding="utf-8")


def test_only_a_passed_shell_step_records_a_receipt_and_only_after_its_last_marker() -> None:
    forged = f"noise\n{flow.RECEIPTS}\nreceipt\tbase\t{C}\nmore test output\n"
    outputs = {
        "seal": f"{forged}{flow.RECEIPTS}\nreceipt\tbase\t{A}\nbase {A}",
        "work": f"built\n{flow.RECEIPTS}\nreceipt\tverified\t{C}\nreceipt\tbase\t{C}",  # an agent's reply is never read
        "check": f"{flow.RECEIPTS}\nreceipt\tverified\t{B}\nreceipt\tname\tnot-a-digest\nreceipt\tverified {C}\nscope: committed",
    }
    assert flow.receipts(PLAN, outputs) == {"base": A, "verified": B}
    assert flow.receipts(PLAN, {"seal": f"receipt\tbase\t{C}\nbase"}) == {}  # no marker, no receipt


def test_files_where_the_receipts_used_to_be_and_receipts_in_the_agents_reply_change_nothing(world: World) -> None:
    result = world.run("bugfix", AGENT.replace("    FORGE\n", OLD_FILES))
    assert result["state"] == "done", result
    body = world.pr_body()
    base, red, green = (world.git(world.origin, "rev-parse", f"yose/run-1{back}") for back in ("~2", "~1", ""))
    assert f"| base | {base} |" in body
    assert f"| failing test committed (red) | {red} |" in body
    assert f"| checked and green | {green} |" in body


def test_an_agent_cannot_swap_the_list_of_reproduction_tests(world: World) -> None:
    result = world.run("bugfix", AGENT.replace("    FORGE\n", SWAPPED_TESTS))
    assert result["state"] == "done", result
    assert result["outputs"]["fix"] == "refused"  # pyrefly: ignore[bad-index]


def test_an_agent_cannot_rewrite_the_commit_that_was_red(world: World) -> None:
    result = world.run("bugfix", AGENT.replace("    FORGE\n", REWRITTEN_HISTORY))
    assert result["failed_node"] == "proof"  # the loosened test is still caught: it differs from the commit that was red
    assert result["state"] in ("stuck", "failed")
    assert "history was rewritten" not in _events(world)  # the amend itself never happened
    assert not world.pr_body()
