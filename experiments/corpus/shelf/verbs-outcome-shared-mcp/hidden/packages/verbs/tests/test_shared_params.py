"""`shared` options are the same on the CLI and on MCP: flags before or after the command, tool arguments, or fixed by the server."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import pytest
import verbs
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import Field
from verb_cli import POSITIONAL


@dataclass(frozen=True)
class Target:
    repo: Annotated[Path | None, Field(description="discover from this directory")] = None
    rev: Annotated[str, Field(description="the revision to read")] = "."


class Kb:
    @verbs.read(open_world=False)
    def where(self, address: Annotated[str | None, POSITIONAL] = None) -> str:
        """Say what the verb was given and what it reads."""
        target = verbs.shared()
        return f"{address}|{target.repo}|{target.rev}|{verbs.surface()}"


class Clash:
    @verbs.read(open_world=False)
    def own(self, rev: str = "own") -> str:
        """A verb with its own `rev`."""
        return rev


def _app(owner: object | None = None) -> verbs.App:
    app = verbs.App("kb", version="1")
    app.include(owner or Kb(), group=None)
    return app


async def _cli(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    assert await (await _app().cli(shared=Target)).run(argv, prog="kb") == 0
    return capsys.readouterr().out.strip()


@pytest.mark.parametrize(
    "argv",
    [
        ["--repo", "r", "--rev", "main", "where", "a"],
        ["where", "a", "--repo", "r", "--rev", "main"],
        ["--repo", "r", "where", "a", "--rev", "main"],
        ["--repo=r", "where", "--rev=main", "a"],
    ],
)
async def test_global_options_may_stand_before_or_after_the_command(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert await _cli(argv, capsys) == "a|r|main|cli"


async def test_the_option_given_first_wins_when_it_is_given_twice(capsys: pytest.CaptureFixture[str]) -> None:
    assert await _cli(["--repo", "first", "where", "--repo", "later"], capsys) == "None|first|.|cli"


async def test_mcp_takes_the_shared_options_as_arguments_of_every_tool() -> None:
    async with Client(await _app().server(shared=Target)) as client:
        tool = next(iter(await client.list_tools()))
        assert set(tool.inputSchema["properties"]) == {"address", "repo", "rev"}
        assert tool.inputSchema["properties"]["rev"]["description"] == "the revision to read"
        assert tool.inputSchema["properties"]["rev"]["default"] == "."
        assert "required" not in tool.inputSchema
        said = await client.call_tool("where", {"address": "a", "repo": "r", "rev": "main"})
        assert said.content[0].text == "a|r|main|mcp"  # type: ignore[union-attr]
        assert (await client.call_tool("where", {})).content[0].text == "None|None|.|mcp"  # type: ignore[union-attr]


async def test_a_server_may_fix_the_shared_options_and_then_refuses_them() -> None:
    server = await _app().server(shared=Target(repo=Path("/pinned"), rev="."), strict_input_validation=True)
    async with Client(server) as client:
        tool = next(iter(await client.list_tools()))
        assert set(tool.inputSchema["properties"]) == {"address"}
        assert (await client.call_tool("where", {"address": "a"})).content[0].text == "a|/pinned|.|mcp"  # type: ignore[union-attr]
        with pytest.raises(ToolError, match="repo"):
            await client.call_tool("where", {"repo": "/elsewhere"})


async def test_a_verb_parameter_named_like_a_shared_one_is_refused_at_build() -> None:
    with pytest.raises(verbs.DeclarationError, match="rev"):
        await _app(Clash()).server(shared=Target)
