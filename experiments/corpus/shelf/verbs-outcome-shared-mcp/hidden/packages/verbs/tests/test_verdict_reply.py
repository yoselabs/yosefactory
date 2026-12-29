"""A verb whose answer is a verdict: `verbs.Outcome` is the text and the exit code in one value, on every surface."""

from __future__ import annotations

from typing import TYPE_CHECKING

import verbs
from fastmcp import Client
from verbs.contract import session

if TYPE_CHECKING:
    import pytest


class Checks:
    @verbs.read(open_world=False)
    def check(self, flow: str | None = None) -> verbs.Outcome:
        """Check the flows; findings are exit 1."""
        if flow is None:
            return verbs.Outcome(exit_code=0, output="clean")
        return verbs.Outcome(exit_code=1, output=f"missing {flow}\nand more")

    @verbs.read(open_world=False)
    def quiet(self) -> verbs.Outcome:
        """Nothing to print."""
        return verbs.Outcome(exit_code=0, output="")

    @verbs.read(open_world=False)
    async def refused(self) -> verbs.Reply[verbs.Outcome]:
        """A reply may carry an outcome; its own code wins on the CLI."""
        return verbs.Reply(verbs.Outcome(exit_code=1, output="no"), exit_code=4)


def _app() -> verbs.App:
    app = verbs.App("checks", version="1")
    app.include(Checks(), group=None)
    return app


async def test_the_cli_prints_the_output_as_it_is_and_exits_with_the_code(capsys: pytest.CaptureFixture[str]) -> None:
    cli = await _app().cli()
    assert await cli.run(["check", "--flow", "flow/x"], prog="c") == 1
    assert capsys.readouterr().out == "missing flow/x\nand more\n"
    assert await cli.run(["check"], prog="c") == 0
    assert capsys.readouterr().out == "clean\n"


async def test_an_empty_output_prints_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    assert await (await _app().cli()).run(["quiet"], prog="c") == 0
    assert capsys.readouterr().out == ""


async def test_a_reply_exit_code_beats_the_outcome_code(capsys: pytest.CaptureFixture[str]) -> None:
    assert await (await _app().cli()).run(["refused"], prog="c") == 4
    assert capsys.readouterr().out == "no\n"


async def test_mcp_answers_the_two_fields_as_structured_content_and_advertises_their_schema() -> None:
    async with Client(await _app().server()) as client:
        reply = await client.call_tool("check", {"flow": "flow/x"})
        assert reply.structured_content == {"exit_code": 1, "output": "missing flow/x\nand more"}
        tools = {t.name: t for t in await client.list_tools()}
    schema = tools["check"].outputSchema
    assert schema is not None
    assert set(schema["properties"]) == {"exit_code", "output"}
    assert set(schema["required"]) == {"exit_code", "output"}


async def test_other_verbs_stay_without_an_output_schema() -> None:
    class Plain:
        @verbs.read(open_world=False)
        def count(self) -> dict[str, int]:
            """Count."""
            return {"n": 1}

    app = verbs.App("plain", version="1")
    app.include(Plain(), group=None)
    async with Client(await app.server()) as client:
        assert [t.outputSchema for t in await client.list_tools()] == [None]


async def test_the_api_replies_with_the_outcome_itself() -> None:
    async with session(await _app().api(auth=lambda inner: inner)) as http:
        assert await http.reply("check", {"flow": "flow/x"}) == {"exit_code": 1, "output": "missing flow/x\nand more"}
