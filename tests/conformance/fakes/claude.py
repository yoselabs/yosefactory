"""A fake ``claude -p --output-format stream-json --verbose``: the message shapes of Claude Code 2.1.358, no model.

Shapes follow the published SDK types (``sdk.d.ts`` 0.3.358: SDKSystemMessage, SDKResultSuccess, SDKResultError,
SDKRateLimitEvent, SDKCompactBoundaryMessage); no full captured line is published. Two things a reader must know:
an API failure (sign-in, limit, 5xx) ends as ``subtype: "success"`` with ``is_error: true`` and ``api_error_status``, and an
error subtype carries ``errors`` and no ``result`` string. The usage-limit and credit wordings are not documented; they are the
words any-agent's ladder knows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type Line = Mapping[str, object]
type Scenario = tuple[Sequence[Line], str, int]

S = "5b1d0c1e-8a53-4c0e-9f43-2d1f6a7b8c90"
INIT: dict[str, object] = {
    "type": "system",
    "subtype": "init",
    "apiKeySource": "oauth",
    "claude_code_version": "2.1.358",
    "cwd": "/w",
    "tools": ["Read", "Glob", "Grep", "Edit", "Write", "Bash"],
    "mcp_servers": [],
    "model": "claude-sonnet-5",
    "permissionMode": "auto",
    "slash_commands": [],
    "output_style": "default",
    "skills": [],
    "plugins": [],
    "uuid": "u-0",
    "session_id": S,
}
USAGE = {"input_tokens": 15, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 5, "output_tokens": 9}
MODEL_USAGE = {
    "claude-sonnet-5": {
        "inputTokens": 15,
        "outputTokens": 9,
        "cacheReadInputTokens": 100,
        "cacheCreationInputTokens": 5,
        "contextWindow": 200000,
        "costUSD": 0.25,
    }
}


def limit(status: str) -> Line:
    info = {"status": status, "rateLimitType": "five_hour", "resetsAt": 1798380000, "utilization": 1 if status == "rejected" else 0.4}
    return {"type": "rate_limit_event", "rate_limit_info": info, "uuid": "u-r", "session_id": S}


WORK = [
    INIT,
    limit("allowed"),
    {
        "type": "assistant",
        "session_id": S,
        "parent_tool_use_id": None,
        "message": {
            "id": "m1",
            "model": "claude-sonnet-5",
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 40, "cache_creation_input_tokens": 5, "output_tokens": 2},
            "content": [
                {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": "ls"}},
                {"type": "tool_use", "id": "tu2", "name": "Edit", "input": {"file_path": "x.py"}},
            ],
        },
    },
    {
        "type": "user",
        "session_id": S,
        "parent_tool_use_id": None,
        "message": {
            "content": [
                {"type": "tool_result", "tool_use_id": "tu1", "content": "a b"},
                {"type": "tool_result", "tool_use_id": "tu2", "content": [{"type": "text", "text": "ok"}]},
            ]
        },
    },
    {
        "type": "system",
        "subtype": "compact_boundary",
        "compact_metadata": {"trigger": "auto", "pre_tokens": 150000, "post_tokens": 30000},
        "uuid": "u-c",
        "session_id": S,
    },
    {
        "type": "assistant",
        "session_id": S,
        "parent_tool_use_id": None,
        "message": {
            "id": "m2",
            "model": "claude-sonnet-5",
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 5, "cache_read_input_tokens": 60, "output_tokens": 7},
            "content": [{"type": "text", "text": "all done"}],
        },
    },
]


def result(text: str | None, *, error: bool = False, subtype: str = "success", **more: object) -> dict[str, object]:
    """An SDKResultSuccess, or with ``text=None`` an SDKResultError (no ``result`` key; the caller passes ``errors``)."""
    base: dict[str, object] = {
        "type": "result",
        "subtype": subtype,
        "duration_ms": 1200,
        "duration_api_ms": 900,
        "is_error": error,
        "num_turns": 2,
        "stop_reason": None if error else "end_turn",
        "total_cost_usd": 0.25,
        "usage": USAGE,
        "modelUsage": MODEL_USAGE,
        "permission_denials": [],
        "uuid": "u-9",
        "session_id": S,
    }
    if text is not None:
        base["result"] = text
    return {**base, **more}


def api_failure(text: str, status: int, kind: str) -> list[Line]:
    """How an API failure ends a run: a synthetic assistant message with the typed ``error``, then a "success" that is an error."""
    zero = {"input_tokens": 0, "output_tokens": 0}
    said = {"id": "m-e", "model": "<synthetic>", "stop_reason": "stop_sequence", "usage": zero, "content": [{"type": "text", "text": text}]}
    return [
        {"type": "assistant", "session_id": S, "parent_tool_use_id": None, "error": kind, "message": said},
        result(text, error=True, api_error_status=status, total_cost_usd=0, modelUsage=dict[str, object]()),
    ]


DENIAL = [{"tool_name": "Bash", "tool_use_id": "tu3", "tool_input": {"command": "git push"}}]
DENIED_LIVE = {
    "type": "system",
    "subtype": "permission_denied",
    "tool_name": "Bash",
    "tool_use_id": "tu3",
    "decision_reason_type": "classifier",
    "message": "Pushing to a remote was not asked for.",
    "session_id": S,
}
REFUSED = {
    "type": "system",
    "subtype": "model_refusal_no_fallback",
    "api_refusal_category": "cyber",
    "api_refusal_explanation": "The request was declined.",
    "session_id": S,
}
BUDGET = result(
    None,
    error=True,
    subtype="error_max_budget_usd",
    errors=["Reached maximum budget ($0.5)"],
    terminal_reason="budget_exhausted",
    total_cost_usd=0.51,
)

SCENARIOS: dict[str, Scenario] = {
    "answer": ([*WORK, result("all done")], "", 0),
    "nocost": ([*WORK, {k: v for k, v in result("all done").items() if k not in ("total_cost_usd", "modelUsage")}], "", 0),
    "denied": ([*WORK[:-1], DENIED_LIVE, WORK[-1], result("all done", permission_denials=DENIAL)], "", 0),
    "limit": ([INIT, limit("rejected"), *api_failure("Claude AI usage limit reached|1798380000", 429, "rate_limit")], "", 1),
    "credit": ([INIT, *api_failure("Credit balance is too low", 400, "billing_error")], "", 1),
    "login": ([INIT, *api_failure("Not logged in · Please run /login", 401, "authentication_failed")], "", 1),
    "refusal": ([INIT, REFUSED, result("", stop_reason="refusal", total_cost_usd=0.01)], "", 0),
    "budget": ([*WORK[:-1], BUDGET], "", 1),
    # the stream says the model call failed and the process still exits 0: the exit code must never decide alone
    "softfail": ([INIT, *api_failure("API Error: 500 Internal server error", 500, "server_error")], "", 0),
    "crash": ([INIT], "boom: the CLI fell over\n", 3),
}

VERSION = "2.1.358 (Claude Code)"
BEFORE = None
