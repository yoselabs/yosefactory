"""Verbs shaped like a hand-written argparse CLI: plain functions, word lists, option lists, built without an event loop."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Annotated

import pytest
import verbs
from fastmcp import Client
from verb_cli import MANY, POSITIONAL
from verbs.contract import session


class Kb:
    @verbs.read(open_world=False)
    def thread(self) -> str:
        """Say where a plain function ran."""
        return "loop" if _in_loop() else "thread"

    @verbs.read(open_world=False)
    def find(self, directory: Annotated[Path, POSITIONAL], words: Annotated[list[str], POSITIONAL]) -> dict[str, object]:
        """Find words (every word must occur)."""
        return {"directory": str(directory), "words": words}

    @verbs.read(open_world=False)
    def review(
        self, directory: Annotated[Path, POSITIONAL] = Path(), *, cards: Annotated[list[str] | None, MANY] = None
    ) -> dict[str, object]:
        """Review cards."""
        return {"directory": str(directory), "cards": cards}


def _in_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return threading.current_thread() is threading.main_thread()


def _app() -> verbs.App:
    app = verbs.App("kb", version="1")
    app.include(Kb(), group=None)
    return app


async def test_a_plain_function_is_a_verb_on_every_surface(capsys: pytest.CaptureFixture[str]) -> None:
    app = _app()
    assert await (await app.cli()).run(["thread"], prog="kb") == 0
    assert capsys.readouterr().out.strip() in {"loop", "thread"}  # the CLI runs it where it is called
    async with Client(await app.server()) as client:
        assert (await client.call_tool("thread", {})).content[0].text == "thread"  # type: ignore[union-attr]
    async with session(await app.api(auth=lambda inner: inner)) as http:
        assert await http.reply("thread", {}) == "thread"


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["find", "d", "a", "b"], {"directory": "d", "words": ["a", "b"]}),
        (["find", "d", "a", "--", "-b"], {"directory": "d", "words": ["a", "-b"]}),
        (["review", "--cards", "a", "b"], {"directory": ".", "cards": ["a", "b"]}),
        (["review", "d", "--cards", "a", "--cards", "b", "c"], {"directory": "d", "cards": ["a", "b", "c"]}),
        (["review"], {"directory": ".", "cards": None}),
    ],
)
async def test_word_lists_and_option_lists_read_like_argparse(
    argv: list[str], expected: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    assert await (await _app().cli()).run(argv, prog="kb") == 0
    assert capsys.readouterr().out.strip() == __import__("json").dumps(expected, separators=(",", ":"))


async def test_a_required_word_list_with_no_word_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert await (await _app().cli()).run(["find", "d"], prog="kb") == 2
    assert "words" in capsys.readouterr().err


async def test_word_lists_and_option_lists_are_json_lists_on_mcp() -> None:
    async with Client(await _app().server()) as client:
        tools = {t.name: t for t in await client.list_tools()}
        assert tools["find"].inputSchema["properties"]["words"] == {"items": {"type": "string"}, "type": "array"}
        assert tools["find"].inputSchema["required"] == ["directory", "words"]
        assert (await client.call_tool("find", {"directory": "d", "words": ["a", "b"]})).structured_content == {
            "directory": "d",
            "words": ["a", "b"],
        }
        assert (await client.call_tool("review", {"cards": ["a", "b"]})).structured_content == {"directory": ".", "cards": ["a", "b"]}


def test_the_cli_is_built_without_an_event_loop() -> None:
    cli = _app().build_cli()
    assert asyncio.run(cli.run(["thread"], prog="kb")) == 0
    assert asyncio.run(_app().build_cli(shared=None).run(["review", "x"], prog="kb")) == 0
