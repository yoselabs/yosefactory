"""``investigation`` end to end with a fake agent: real runner, slot, check scripts and git; no model, no network."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from yosefactory.fakes import World

TASK = "Why does add(2, 3) return -1?"
REPORT = "docs/investigations/run-1.md"

# The fake agent's moves. ``prompt`` and ``again`` (this is a retry) are given by the fake claude.
SETUP = """
import pathlib
source, yose = pathlib.Path("calc.py"), pathlib.Path(".yose")
seed = "def add(a, b):\\n    return a - b\\n\\n\\ndef double(a):\\n    return a * 2\\n"
def report(where="calc.py:2", quote="return a - b", extra="", status="Answered:"):
    (yose / "report.md").write_text(
        "# add subtracts instead of adding\\n\\n"
        f"## Answer\\n{status} add returns a - b, so add(2, 3) is -1.\\n\\n"
        f"## Evidence\\n- add subtracts its arguments {where} `{quote}`\\n"
        "- double is tested and add is not: tests/test_double.py:1-5 `assert double(2) == 4`\\n"
        "- the call gives -1 `$ python -c 'import calc; print(calc.add(2, 3))'` `-1`\\n\\n"
        f"## Guesses\\nnone{extra}\\n\\n"
        "## Proposed tickets\\n- Make add return the sum: change the operator at calc.py:2 and add a test.\\n\\n"
        "## Not checked\\nWhether any caller relies on the subtraction.\\n"
    )
"""
GOOD = SETUP + "report()\n"
MISQUOTES_ONCE = SETUP + "report() if again else report(quote='return a + b')\n"
WRONG_LINE = SETUP + "report(where='calc.py:6')\n"
NO_SUCH_FILE = SETUP + "report(where='src/sums.py:2')\n"
CITES_ITS_OWN_FILE = SETUP + "pathlib.Path('.yose/proof.py').write_text('return a - b\\n')\nreport(where='.yose/proof.py:1')\n"
EDITS_SOURCE_ONCE = SETUP + "source.write_text(seed if again else seed.replace('a - b', 'a + b'))\nreport()\n"
TOO_LONG = SETUP + "report(extra=' word' * 800)\n"
UNANSWERED = SETUP + (
    "(yose / 'report.md').write_text('# Why add returns -1 cannot be told from here\\n\\n"
    "## Answer\\nUnanswered: the repository does not say what add is meant to return; its author would know.\\n\\n"
    "## Evidence\\nnone\\n\\n## Guesses\\nnone\\n\\n## Proposed tickets\\nnone\\n\\n## Not checked\\nThe history.\\n')\n"
)
ANSWERED_WITHOUT_TICKETS = SETUP + "report()\np = yose / 'report.md'\np.write_text(p.read_text().replace('- Make add', 'none. Make add'))\n"
SILENT = SETUP


def test_investigation_publishes_the_report_as_the_only_change(world: World) -> None:
    result = world.run("investigation", GOOD, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result) == ["install", "seal", "investigate", "report_check", "publish", "findings"]
    assert world.published() == ["add subtracts instead of adding", "first"]
    assert "Answered: add returns a - b, so add(2, 3) is -1." in world.pr_body()
    assert world.git(world.origin, "diff", "--name-only", "main", "yose/run-1") == REPORT
    assert world.git(world.origin, "show", f"yose/run-1:{REPORT}").startswith("# add subtracts instead of adding")


def test_investigation_sends_back_a_quote_that_is_not_at_the_cited_line(world: World) -> None:
    result = world.run("investigation", MISQUOTES_ONCE, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[2:6] == ["investigate", "report_check!", "investigate", "report_check"]


def test_investigation_rejects_a_real_quote_cited_too_far_from_where_it_is(world: World) -> None:
    result = world.run("investigation", WRONG_LINE, task=TASK)  # line 6 is `return a * 2`; `return a - b` is four lines up
    assert (result["state"], result["failed_node"]) == ("stuck", "report_check")
    assert not world.pr_body()


def test_investigation_rejects_a_citation_of_a_file_that_does_not_exist(world: World) -> None:
    result = world.run("investigation", NO_SUCH_FILE, task=TASK)
    assert (result["state"], result["failed_node"]) == ("stuck", "report_check")
    assert "publish" not in world.ran(result)
    assert world.ran(result)[-1] == "findings"
    assert not world.pr_body()


def test_investigation_rejects_a_citation_of_a_file_the_investigator_wrote(world: World) -> None:
    result = world.run("investigation", CITES_ITS_OWN_FILE, task=TASK)
    assert (result["state"], result["failed_node"]) == ("stuck", "report_check")


def test_investigation_sends_back_an_investigator_that_edits_the_source(world: World) -> None:
    result = world.run("investigation", EDITS_SOURCE_ONCE, task=TASK)
    assert result["state"] == "done"
    assert world.ran(result)[2:6] == ["investigate", "report_check!", "investigate", "report_check"]
    assert "a - b" in world.git(world.origin, "show", "yose/run-1:calc.py")


def test_investigation_rejects_a_report_over_the_word_limit(world: World) -> None:
    result = world.run("investigation", TOO_LONG, task=TASK)
    assert (result["state"], result["failed_node"]) == ("stuck", "report_check")
    assert not world.pr_body()


def test_investigation_accepts_unanswered_with_no_evidence_and_no_tickets(world: World) -> None:
    result = world.run("investigation", UNANSWERED, task=TASK)
    assert result["state"] == "done"
    assert "Unanswered: the repository does not say" in world.pr_body()


def test_investigation_rejects_an_answer_that_proposes_no_ticket(world: World) -> None:
    result = world.run("investigation", ANSWERED_WITHOUT_TICKETS, task=TASK)
    assert (result["state"], result["failed_node"]) == ("stuck", "report_check")


def test_investigation_ends_without_a_pull_request_when_there_is_no_report(world: World) -> None:
    result = world.run("investigation", SILENT, task=TASK)
    assert (result["state"], result["failed_node"]) == ("stuck", "report_check")
    assert world.ran(result)[-1] == "findings"
    assert not world.pr_body()
