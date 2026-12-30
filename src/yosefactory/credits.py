from __future__ import annotations

import json
from typing import TYPE_CHECKING, override

from any_agent import ClaudeHarness

if TYPE_CHECKING:
    from any_agent.events import HarnessEvent

__all__ = ["CreditsAwareClaude"]


class CreditsAwareClaude(ClaudeHarness):
    on_credits = False

    @override
    def parse_line(self, line: str) -> list[HarnessEvent]:
        if '"rate_limit_event"' in line:
            try:
                info = json.loads(line).get("rate_limit_info")
            except ValueError:
                info = None
            if isinstance(info, dict) and (info.get("isUsingOverage") is True or info.get("overageInUse") is True):
                self.on_credits = True
        return super().parse_line(line)
