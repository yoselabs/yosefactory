"""``python -m yosefactory``: the command line, or ``mcp`` for the MCP server on stdio."""

from __future__ import annotations

import asyncio
import signal
import sys

import verbs

from yosefactory import writers
from yosefactory.app import ALIASES, app, exit_for


async def _main(argv: list[str]) -> int:
    if argv[:1] == ["mcp"]:
        await (await app.server()).run_async()
        return 0
    return await (await app.cli(aliases=ALIASES, hooks=verbs.CliHooks(exit_for=exit_for))).run(argv)


def _stop(signum: int, _frame: object) -> None:
    """Told to stop: kill what the nodes started first, so nothing goes on writing in a slot nobody holds."""
    writers.stop_mine()
    sys.exit(128 + signum)


def main() -> None:
    """The ``yose`` command."""
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGHUP, _stop)
    sys.exit(asyncio.run(_main(sys.argv[1:])))


if __name__ == "__main__":
    main()
