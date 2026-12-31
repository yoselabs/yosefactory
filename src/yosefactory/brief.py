"""What one step hands to the next: a short note at the end of its answer, and how the next step's prompt picks it up.

Measured on 16 past tasks (docs/context-recipe.md): a step that got the previous step's note did the same work as one that got the
whole output, and both cost less than a step that got nothing. The note is asked for last in the prompt, so it lands at the end of
the answer, which is the part the runner keeps.
"""

from __future__ import annotations

__all__ = ["HEADING", "ask", "handoff"]

HEADING = "## Handoff"

_ASK = f"""## What to leave for the next step
End your answer with a section headed `{HEADING}`, at most 150 words, with these fields:
goal: one sentence
change: one line per file, as `path:symbol` and what was done or is to be done there
tests: where the tests for this are and what they assert
pitfalls: what would cost the next step a wrong turn (leave out if none)
open: what you could not settle (leave out if none)"""

_OPEN = "Where the note lists something as open, settle it from the task text, not from the note."


def ask() -> str:
    """The closing section of every agent prompt: the note the step must end its answer with."""
    return _ASK


def handoff(name: str, text: str, limit: int) -> str:
    """The prompt section for what step ``name`` said: its handoff note when it left one, otherwise the end of its answer.

    A fallback that had to be cut says so: a tail read as the whole answer is a wrong turn waiting to happen.
    """
    at = text.rfind(HEADING)
    if at >= 0:
        note = text[at + len(HEADING) :].strip()
        if note:
            return f"## Handoff from {name}\n{note[:limit]}\n\n{_OPEN}"
    if len(text) > limit:
        return f"## Output of {name}\n(cut: the last {limit} of {len(text)} characters)\n{text[-limit:]}"
    return f"## Output of {name}\n{text}"
