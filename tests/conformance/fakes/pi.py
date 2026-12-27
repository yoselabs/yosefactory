"""A fake ``pi --mode json -p``: the event shapes of the Pi coding agent 1.12.0, no model.

Shapes follow ``packages/coding-agent/docs/json.md`` and ``message-types.md``. What a reader must know: JSON mode exits 0 even
when the last assistant message ended with ``stopReason`` error, aborted or length; exit 1 is only a startup failure (the
missing-key text below was observed on 1.12.0). There is no refusal stop reason: a provider's refusal is ``stopReason: "error"``
with the provider's own word kept in ``rawStopReason``. Cost is per assistant message (``usage.cost.total``); compaction has its
own events; the context window and quota are not in the stream at all.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type Line = Mapping[str, object]
type Scenario = tuple[Sequence[Line], str, int]

SESSION = {"type": "session", "version": 3, "id": "01a2b769-46ba-70f2-8729-2d4563fa660b", "timestamp": "2026-12-27T12:10:59Z", "cwd": "/w"}
HEAD = [SESSION, {"type": "agent_start"}, {"type": "turn_start"}]
TAIL = [{"type": "agent_end", "willRetry": False}, {"type": "agent_settled", "aborted": False}]
NO_KEY = "No API key found for openai.\n\nUse /login to log into a provider via OAuth or API key. See:\n  docs/providers.md\n"


def usage(fresh: int, out: int, read: int = 0, write: int = 0, cost: float | None = None) -> dict[str, object]:
    counts: dict[str, object] = {"input": fresh, "output": out, "cacheRead": read, "cacheWrite": write}
    counts["totalTokens"] = fresh + out + read + write
    if cost is not None:
        counts["cost"] = {"input": cost, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": cost}
    return counts


def message(content: list[Line], stop: str, counts: dict[str, object], at: int, **more: object) -> dict[str, object]:
    body = {"role": "assistant", "api": "openai-completions", "provider": "openai", "model": "gpt-4o-mini", "content": content}
    return {"type": "message_end", "message": {**body, "usage": counts, "stopReason": stop, "timestamp": at, **more}}


def work(*, cost: bool = True) -> list[Line]:
    calls: list[Line] = [
        {"type": "toolCall", "id": "b1", "name": "bash", "arguments": {"command": "ls"}},
        {"type": "toolCall", "id": "e1", "name": "edit", "arguments": {"path": "x.py"}},
    ]
    first = message(calls, "toolUse", usage(10, 3, 2, 1, 0.001 if cost else 0), 1)
    last = message([{"type": "text", "text": "all done"}], "stop", usage(2000, 4, 3, 1, 0.002 if cost else 0), 2)
    summary = {"summary": "Summary of conversation...", "firstKeptEntryId": "abc123", "tokensBefore": 150000, "estimatedTokensAfter": 32000}
    return [
        *HEAD,
        first,
        {"type": "tool_execution_start", "toolCallId": "b1", "toolName": "bash", "args": {"command": "ls"}},
        {
            "type": "tool_execution_end",
            "toolCallId": "b1",
            "toolName": "bash",
            "result": {"content": [{"type": "text", "text": "a b"}]},
            "isError": False,
            "durationMs": 25,
        },
        {"type": "tool_execution_start", "toolCallId": "e1", "toolName": "edit", "args": {"path": "x.py"}},
        {
            "type": "tool_execution_end",
            "toolCallId": "e1",
            "toolName": "edit",
            "result": {"content": [{"type": "text", "text": "ok"}]},
            "isError": False,
            "durationMs": 5,
        },
        {"type": "turn_end", "message": first["message"]},
        {"type": "compaction_start", "reason": "threshold"},
        {"type": "compaction_end", "reason": "threshold", "result": summary, "aborted": False, "willRetry": False},
        {"type": "turn_start"},
        last,
        {"type": "turn_end", "message": last["message"]},
        *TAIL,
    ]


def error(text: str, *, retried: bool = False, **more: object) -> list[Line]:
    """A model call that failed: the assistant message ends with stopReason error. ``retried`` adds Pi's own retries around it."""
    said = message([], "error", usage(0, 0, cost=0), 1, errorMessage=text, **more)
    retry: list[Line] = [
        {"type": "auto_retry_start", "attempt": 1, "maxAttempts": 3, "delayMs": 2000, "errorMessage": text},
        said,
        {"type": "auto_retry_end", "success": False, "attempt": 3, "finalError": text},
    ]
    return [*HEAD, said, *(retry if retried else ()), {"type": "turn_end", "message": said["message"]}, *TAIL]


SCENARIOS: dict[str, Scenario] = {
    "answer": (work(), "", 0),
    "nocost": (work(cost=False), "", 0),
    "limit": (error("429 Rate limit reached for gpt-4o-mini. Please try again in 20s.", retried=True), "", 0),
    "credit": (error("400 Your credit balance is too low to access the Anthropic API."), "", 0),
    "login": ([SESSION], NO_KEY, 1),
    "refusal": (error("The model refused to complete the request", rawStopReason="refusal"), "", 0),
    "softfail": (error("500 Internal server error"), "", 0),  # what Pi really does: the model call failed, exit 0
    "crash": ([], "boom: the CLI fell over\n", 1),
}

VERSION = "1.12.0"
BEFORE = None
