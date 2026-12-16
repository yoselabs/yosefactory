"""``python -m yosefactory``: the command line, or ``mcp`` for the MCP server on stdio."""

from __future__ import annotations

import asyncio
import sys

from yosefactory.app import ALIASES, app


async def _main(argv: list[str]) -> int:
    if argv[:1] == ["mcp"]:
        await (await app.server()).run_async()
        return 0
    return await (await app.cli(aliases=ALIASES)).run(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
