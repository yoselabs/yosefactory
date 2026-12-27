"""A fake ``codex exec --json``: the event shapes of Codex CLI 0.180.0, no model.

``--json`` carries the thread, items and one usage record per turn. Per-request tokens, the context window, quota windows and
compaction are only in the rollout file under ``$CODEX_HOME/sessions``, so the fake writes one. Exit codes are 0 or 1 and nothing
else. The limit, credit and spend-cap messages are the format strings of ``protocol/src/error.rs`` (curly apostrophe included).
A model that declines in prose leaves no marker at all.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

type Line = Mapping[str, object]
type Scenario = tuple[Sequence[Line], str, int]

THREAD = "0199a213-81c0-7800-8aa1-bbab2a035a53"
START = [{"type": "thread.started", "thread_id": THREAD}, {"type": "turn.started"}]
DONE = {
    "type": "turn.completed",
    "usage": {
        "input_tokens": 100,
        "cached_input_tokens": 40,
        "cache_write_input_tokens": 0,
        "output_tokens": 7,
        "reasoning_output_tokens": 3,
    },
}
WORK = [
    *START,
    {"type": "item.started", "item": {"id": "item_1", "type": "command_execution", "command": "ls", "status": "in_progress"}},
    {
        "type": "item.completed",
        "item": {
            "id": "item_1",
            "type": "command_execution",
            "command": "ls",
            "aggregated_output": "a b",
            "exit_code": 0,
            "status": "completed",
        },
    },
    {"type": "item.started", "item": {"id": "item_2", "type": "file_change", "changes": [{"path": "x.py", "kind": "update"}]}},
    {
        "type": "item.completed",
        "item": {"id": "item_2", "type": "file_change", "changes": [{"path": "x.py", "kind": "update"}], "status": "completed"},
    },
    {"type": "item.completed", "item": {"id": "item_3", "type": "agent_message", "text": "all done"}},
    DONE,
]
DECLINED = {
    "type": "item.completed",
    "item": {
        "id": "item_4",
        "type": "command_execution",
        "command": "git push",
        "aggregated_output": "",
        "exit_code": None,
        "status": "declined",
    },
}
ASKS = (
    "WARNING: This thread is configured to ask a human for approval. `codex exec` runs non-interactively and immediately rejects "
    "approval requests it receives.\n"
)
HIT_LIMIT = "You\u2019ve hit your usage limit. Visit https://chatgpt.com/settings/usage to purchase more credits"
NO_CREDITS = "Your workspace is out of credits. Add credits to continue."
SPEND_CAP = "You hit your spend cap set in your workspace. Increase your spend cap to continue."
PROSE = {"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": "I can\u2019t help with that."}}


def failed(message: str) -> list[Line]:
    return [*START, {"type": "error", "message": message}, {"type": "turn.failed", "error": {"message": message}}]


SCENARIOS: dict[str, Scenario] = {
    "answer": (WORK, "", 0),
    "nocost": (WORK, "", 0),
    "denied": ([*WORK[:-2], DECLINED, *WORK[-2:]], ASKS, 0),
    "limit": (failed(HIT_LIMIT), "", 1),
    "credit": (failed(NO_CREDITS), "", 1),
    "spendcap": (failed(SPEND_CAP), "", 1),
    "login": ([], "Error: Not logged in. Run `codex login` or set CODEX_API_KEY.\n", 1),
    "refusal": ([*START, PROSE, DONE], "", 0),
    # Codex itself exits 1 after turn.failed; this is the stream saying failed while the exit code says 0
    "softfail": (failed("stream disconnected before completion: error sending request"), "", 0),
    "crash": ([], "boom: the CLI fell over\n", 1),
}

VERSION = "codex-cli 0.180.0"

WINDOWS = {
    "limit": {"primary": {"used_percent": 100, "window_minutes": 300, "resets_at": 1798380000}, "secondary": None},
    "credit": {"primary": None, "secondary": None, "credits": {"has_credits": False, "unlimited": False, "balance": "0"}},
}
REACHED = {"limit": "rate_limit_reached", "credit": "workspace_owner_credits_depleted"}


def rollout(name: str) -> None:
    """Leave the thread's rollout where Codex does: ``sessions/YYYY/MM/DD/rollout-<time>-<thread>.jsonl``."""
    if name in ("login", "crash"):
        return
    now = dt.datetime.now(dt.UTC)
    home = Path(os.environ.get("CODEX_HOME") or Path(os.environ["HOME"]) / ".codex")
    folder = home / "sessions" / now.strftime("%Y/%m/%d")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = (now + dt.timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    limits: dict[str, object] = {
        "limit_id": "codex",
        "primary": {"used_percent": 40, "window_minutes": 300, "resets_at": 1798380000},
        "secondary": {"used_percent": 12, "window_minutes": 10080, "resets_at": 1798900000},
        "plan_type": "plus",
        **WINDOWS.get(name, {}),
    }
    if name in REACHED:
        limits["rate_limit_reached_type"] = REACHED[name]
    last = {"input_tokens": 100, "cached_input_tokens": 40, "cache_write_input_tokens": 0, "output_tokens": 7}
    info = {"total_token_usage": {**last, "reasoning_output_tokens": 3, "total_tokens": 107}, "last_token_usage": last}
    count = {"type": "token_count", "info": {**info, "model_context_window": 272000}, "rate_limits": limits}
    lines: list[Line] = [
        {"timestamp": stamp, "type": "session_meta", "payload": {"id": THREAD, "cli_version": "0.180.0", "originator": "codex_exec"}},
        {"timestamp": stamp, "type": "turn_context", "payload": {"cwd": str(Path.cwd()), "model": "gpt-5.5", "effort": "medium"}},
        {"timestamp": stamp, "type": "event_msg", "payload": count},
    ]
    if name in ("answer", "nocost", "denied"):
        lines.append({"timestamp": stamp, "type": "compacted", "payload": {"message": "summary", "window_number": 2}})
    name_ = f"rollout-{now.strftime('%Y-%m-%dT%H-%M-%S')}-{THREAD}.jsonl"
    (folder / name_).write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


BEFORE = rollout
