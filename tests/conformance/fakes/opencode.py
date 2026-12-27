"""A fake ``opencode run --format json``: the event shapes of OpenCode 1.19.6 (the V1 line any-agent speaks), no model.

Shapes are V1's ``packages/opencode/src/cli/cmd/run.ts``: a tool row has ``callID`` and appears when it ends, an error is
``{name, data: {message}}`` and sets exit 1. A provider's content filter (a refusal) ends as ``step_finish`` reason
``content-filter`` followed by a ``ContentFilterError`` (``session/prompt.ts``). A rule that forbids a call answers the tool with
``permission.ts``'s DeniedError text and the run goes on. Compaction, the context window and quota are not in this stream.
OpenCode 2.x (``@opencode/cli``) is another dialect: ``error: {type, message}``, other flags; no fake for it yet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type Line = Mapping[str, object]
type Scenario = tuple[Sequence[Line], str, int]

S = "ses_1"
TOKENS = {"input": 2000, "output": 4, "reasoning": 1, "cache": {"read": 5, "write": 3}}
EDIT = {
    "callID": "o2",
    "tool": "edit",
    "state": {"status": "completed", "input": {"filePath": "x.py"}, "output": "ok", "time": {"start": 1, "end": 501}},
}
BASH = {
    "callID": "o1",
    "tool": "bash",
    "state": {
        "status": "completed",
        "input": {"command": "ls"},
        "output": "a b",
        "metadata": {"exit": 0},
        "time": {"start": 1000, "end": 7000},
    },
}
RULE = "The user has specified a rule which prevents you from using this specific tool call. Here are some of the relevant rules "
REJECTED = {
    "callID": "o4",
    "tool": "bash",
    "state": {
        "status": "error",
        "input": {"command": "git push"},
        "error": RULE + '[{"permission":"bash","pattern":"git push*","action":"deny"}]',
    },
}
BLOCKED = "The response was blocked by the provider's content filter"


def step(reason: str, tokens: Mapping[str, object], cost: float | None) -> Line:
    part = {"type": "step-finish", "reason": reason, "tokens": tokens, **({} if cost is None else {"cost": cost})}
    return {"type": "step_finish", "sessionID": S, "part": part}


def work(*, cost: bool = True, extra: tuple[Line, ...] = ()) -> list[Line]:
    first = {"input": 10, "output": 1, "reasoning": 0, "cache": {"read": 0, "write": 0}}
    return [
        {"type": "step_start", "sessionID": S, "part": {"type": "step-start"}},
        {"type": "tool_use", "sessionID": S, "part": BASH},
        {"type": "tool_use", "sessionID": S, "part": EDIT},
        *({"type": "tool_use", "sessionID": S, "part": part} for part in extra),
        step("tool-calls", first, 0.01 if cost else 0),
        {"type": "step_start", "sessionID": S, "part": {"type": "step-start"}},
        {"type": "text", "sessionID": S, "part": {"type": "text", "text": "all done"}},
        step("stop", TOKENS, 0.02 if cost else 0),
    ]


def error(name: str, message: str, **data: object) -> list[Line]:
    return [{"type": "error", "sessionID": S, "error": {"name": name, "data": {"message": message, **data}}}]


REFUSAL = [
    {"type": "step_start", "sessionID": S, "part": {"type": "step-start"}},
    step("content-filter", {"input": 10, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}, 0.01),
    *error("ContentFilterError", BLOCKED),
]

SCENARIOS: dict[str, Scenario] = {
    "answer": (work(), "", 0),
    "nocost": (work(cost=False), "", 0),
    "denied": (work(extra=(REJECTED,)), "", 0),
    "limit": (error("APIError", "Rate limit reached for requests, try again later", statusCode=429, isRetryable=True), "", 1),
    "credit": (error("APIError", "Insufficient credits. Add more using https://openrouter.ai/settings/credits", statusCode=402), "", 1),
    "login": (error("ProviderAuthError", "Invalid API key", providerID="openrouter"), "", 1),
    "refusal": (REFUSAL, "", 1),
    # V1 sets exit 1 with its error line; this is the stream saying failed while the exit code says 0
    "softfail": (error("APIError", "Internal server error", statusCode=500), "", 0),
    "crash": ([], "boom: the CLI fell over\n", 1),
}

VERSION = "1.19.6"
BEFORE = None
