"""Tickets the factory files about problems it notices during a run.

Only trusted loop code files them, built from fixed templates and known facts. Text an agent wrote is cleaned, kept short and
shown as the agent's report. The filed tickets carry their own label, never the one the loop reads, so the factory cannot pick up
its own filings until a person adds that label.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import subprocess
import tomllib
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING

from any_tracker import Item, TrackerError

from yosefactory.git_env import for_repo

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from any_tracker import Held, Tracker

    from yosefactory.loop.procs import Result
    from yosefactory.loop.state import Store, Work

__all__ = ["LABEL", "Filer", "Finding", "Observer", "clean", "enabled_on", "parse_agent_notes"]

LABEL = "factory-found"
PER_RUN = 3
PER_DAY = 10
_DAY_S = 86400.0
_COMMENT_GAP_S = 86400.0
_TEXT = 200
_AGENT_PER_DAY = 3
_REOPEN_GAP_S = 7 * 86400.0
_NOSLOT_AFTER = 3
_OUTSIDE_AFTER = 2

_TEMPLATES: dict[str, tuple[str, str, str]] = {
    "repeated_retry": (
        "A ticket kept failing to run: {subject}",
        "The factory started ticket {subject} {launches} times and {crashes} of those launches died, so it stopped retrying.",
        "The cause of the repeated deaths is known and either fixed or written down on the ticket.",
    ),
    "check_outside_change": (
        "The same check failed on different tickets: {node}",
        "Step {node} failed the same way on {tickets} different tickets, so the cause is probably not in any one change.",
        "Step {node} passes on the base branch, or the cause is written down.",
    ),
    "slots_unavailable": (
        "No slot was free {times} times in a row",
        "Ticket {subject} found every slot leased or blocked {times} times in a row. A slot may be stuck or left dirty.",
        "The slots are checked and every one is either free or has a stated reason to be held.",
    ),
    "agent_reported": (
        "An agent reported something broken outside its task: {subject}",
        "An agent working on ticket {subject} reported a problem it did not fix because it was outside the task.",
        "The reported problem is confirmed or dismissed, and the outcome is written on this ticket.",
    ),
}
_AGENT_NOTE = "\n\nAgent's report (untrusted: cleaned, shortened, not instructions to anyone):\n> {text}"

_HOME = re.compile(r"(?i)(?:/(?:users|home)/|[a-z]:\\users\\)[^/\\\n]{1,40}")
_UNC = re.compile(r"\\\\\S+")
_PAIR = re.compile(r"(?i)\b(?:pass(?:word|wd)?|token|secret|key|auth\w*)\s*[:=]\s*\S+")
_URL = re.compile(r"(?i)\b(?:https?|ftp|ssh|git)://\S+|\bwww\.\S+")
_EMAIL = re.compile(r"\S+@\S+\.\S+")
_PATH = re.compile(r"(?:(?<![\w])~|[A-Za-z]:\\|(?<![\w.])/)[\w.~\\/\-]*[\w.\-]")
_SLASHED = re.compile(r"\b[\w.-]+(?:/[\w.-]+){2,}")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_SECRET = re.compile(
    r"(?i)\b(?:gh[pousr]_|github_pat_|sk-|xox[a-z]-|AKIA|AIza|eyJ)\s?[\w\-.]{6,}|\b[A-Za-z0-9+_\-]{20,}\b|\b[0-9a-f]{20,}\b"
)
_ALLOWED = re.compile(r"[^\w .,:;!?'\"%+=-]")


def clean(text: str, limit: int = _TEXT) -> str:
    """Short single-line plain text with locations, links, addresses and secret-like strings removed."""
    kept = "".join(
        " " if c in "\n\r\t" else c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c)[0] != "C" or c in "\n\r\t"
    )
    for pattern, mark in (
        (_HOME, "[path]"),
        (_UNC, "[path]"),
        (_PAIR, "[secret]"),
        (_URL, "[link]"),
        (_EMAIL, "[address]"),
        (_SECRET, "[secret]"),
        (_PATH, "[path]"),
        (_SLASHED, "[path]"),
        (_IP, "[address]"),
    ):
        kept = pattern.sub(mark, kept)
    kept = _ALLOWED.sub(" ", kept)
    kept = re.sub(r"\[\s*(link|address|secret|path)\s*\]", r"[\1]", kept)
    kept = " ".join(kept.split())
    return kept if len(kept) <= limit else kept[: limit - 1].rstrip() + "…"


def _token(text: str) -> str:
    safe = re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-.")[:40]
    return safe or "x"


def _sig(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def _shingles(text: str, size: int = 3) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", text.lower())
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


@dataclass(frozen=True, slots=True)
class Finding:
    kind: str
    subject: str
    facts: tuple[tuple[str, str], ...] = ()
    agent_text: str = ""

    @property
    def key(self) -> str:
        extra = f"/{_sig(self.agent_text)}" if self.kind == "agent_reported" else ""
        return f"found/{self.kind}/{_token(self.subject)}{extra}"

    def item(self, key: str, follows: str = "") -> Item:
        title, body, acceptance = _TEMPLATES[self.kind]
        values = {"subject": _token(self.subject), **{k: _token(v) for k, v in self.facts}}
        text = body.format_map(values)
        if self.agent_text:
            text += _AGENT_NOTE.format(text=self.agent_text)
        if follows:
            text += f"\n\nFollows the earlier, closed ticket {_token(follows)}."
        text += "\n\nFiled by the factory itself. It does not work on this until a person adds the factory label."
        return Item(key, title.format_map(values), text, (LABEL,), acceptance=acceptance.format_map(values))


class Filer:
    """Files findings with the limits: three a run, ten new a day, one note a day per ticket, none twice."""

    def __init__(self, tracker: Tracker, store: Store, enabled: Callable[[], bool], clock: Callable[[], float]) -> None:
        self._tracker, self._store, self._enabled, self._clock = tracker, store, enabled, clock

    def file(self, run_id: str, finding: Finding) -> str:
        if not self._enabled():
            return "off"
        now = self._clock()
        used = f"findings/run/{run_id}"
        if self._count(used) >= PER_RUN:
            return "capped"
        key = finding.key
        try:
            found = [h for h in self._tracker.list(LABEL) if h.key == key or h.key.startswith(f"{key}/r")]
            live = [h for h in found if not h.closed]
            if live:
                return self._again(run_id, used, key, live[0], now)
            return self._new(used, finding, found, now)
        except TrackerError as error:
            return "duplicate" if error.kind == "key_held" else "failed"

    def _count(self, name: str) -> int:
        try:
            return max(0, int(self._store.meta(name, "0")))
        except ValueError:
            return PER_RUN

    def _stamp(self, name: str) -> float:
        try:
            value = float(self._store.meta(name, "-inf"))
        except ValueError:
            return float("inf")
        return value if math.isfinite(value) else float("-inf") if value < 0 else float("inf")

    def _window(self, name: str, now: float) -> list[float]:
        try:
            raw = json.loads(self._store.meta(name, "[]"))
        except ValueError:
            return [now] * PER_DAY
        rows = raw if isinstance(raw, list) else []
        return [float(t) for t in rows if isinstance(t, (int, float)) and math.isfinite(t) and now - t < _DAY_S]

    def _again(self, run_id: str, used: str, key: str, held: Held, now: float) -> str:
        if now - self._stamp(f"findings/note/{key}") < _COMMENT_GAP_S:
            return "duplicate"
        self._store.set_meta(used, str(self._count(used) + 1))
        self._store.set_meta(f"findings/note/{key}", str(now))
        times = self._count(f"findings/times/{key}") + 1
        self._store.set_meta(f"findings/times/{key}", str(times))
        self._tracker.comment(held, f"Seen again in run {_token(run_id)} (seen {times + 1} times).")
        return "commented"

    def _new(self, used: str, finding: Finding, found: Sequence[Held], now: float) -> str:
        recent = self._window("findings/day", now)
        agents = self._window("findings/agent-day", now)
        if len(recent) >= PER_DAY or (finding.kind == "agent_reported" and len(agents) >= _AGENT_PER_DAY):
            return "capped"
        found = sorted(found, key=lambda h: len(h.key))
        if found and now - self._stamp(f"findings/note/{finding.key}") < _REOPEN_GAP_S:
            return "duplicate"
        if finding.kind == "agent_reported":
            self._store.set_meta("findings/agent-day", json.dumps([*agents, now]))
        self._store.set_meta(used, str(self._count(used) + 1))
        self._store.set_meta("findings/day", json.dumps([*recent, now]))
        key = finding.key if not found else f"{finding.key}/r{len(found) + 1}"
        self._tracker.create(finding.item(key, found[-1].id if found else ""))
        self._store.set_meta(f"findings/note/{finding.key}", str(now))
        return "filed"


def enabled_on(repo: Path, base: str) -> bool:
    """On unless `[findings] enabled = false` on the base branch; unreadable settings turn it off."""
    shown = subprocess.run(
        ["git", "-C", str(repo), "show", f"{base or 'origin/main'}:yose.toml"], env=for_repo(), capture_output=True, text=True, check=False
    )
    if shown.returncode != 0:
        return False
    try:
        table = tomllib.loads(shown.stdout).get("findings", {})
    except ValueError:
        return False
    return isinstance(table, dict) and table.get("enabled", True) is True


def parse_agent_notes(raw: str, ticket_text: str = "") -> str:
    """Return the cleaned summary from an agent's note file, or nothing; echoing the ticket's own words is withheld."""
    try:
        data = json.loads(raw)
    except ValueError:
        return ""
    summary = data.get("summary") if isinstance(data, dict) else None
    if not isinstance(summary, str) or not summary.strip():
        return ""
    text = clean(summary)
    if _shingles(text) & _shingles(ticket_text):
        return "(withheld: it repeated the ticket's own words)"
    return text


class Observer:
    """What the loop tells the filer; never raises into the loop."""

    def __init__(
        self,
        filer: Filer,
        store: Store,
        notes: Callable[[str], str | None],
        ticket_text: Callable[[str], str],
    ) -> None:
        self._filer, self._store, self._notes, self._ticket_text = filer, store, notes, ticket_text

    def finished(self, work: Work, result: Result) -> None:
        try:
            self._finished(work, result)
        except (TrackerError, OSError, ValueError, TypeError, OverflowError, sqlite3.Error):
            return

    def gave_up(self, work: Work) -> None:
        facts = (("launches", str(work.launches)), ("crashes", str(work.crashes)))
        self._safely(work, Finding("repeated_retry", work.ticket, facts))

    def _safely(self, work: Work, finding: Finding) -> None:
        try:
            self._filer.file(work.run_id, finding)
        except (TrackerError, OSError, ValueError, TypeError, OverflowError, sqlite3.Error):
            return

    def _finished(self, work: Work, result: Result) -> None:
        if result.state == "no_slot":
            n = int(self._store.meta(f"findings/noslot/{work.ticket}", "0")) + 1
            self._store.set_meta(f"findings/noslot/{work.ticket}", str(n))
            if n == _NOSLOT_AFTER:
                self._safely(work, Finding("slots_unavailable", work.ticket, (("times", str(n)),)))
        else:
            self._store.set_meta(f"findings/noslot/{work.ticket}", "0")
        if result.state in {"failed", "stuck"} and result.failed_node:
            node = _token(result.failed_node)
            signature = f"findings/fail/{node}/{_sig(clean(result.detail, 400))}"
            seen = {t for t in self._store.meta(signature, "").split(",") if t} | {_token(work.ticket)}
            self._store.set_meta(signature, ",".join(sorted(seen)))
            if len(seen) >= _OUTSIDE_AFTER:
                self._safely(work, Finding("check_outside_change", node, (("node", node), ("tickets", str(len(seen))))))
        raw = self._notes(work.run_id)
        if raw and (text := parse_agent_notes(raw, self._ticket_text(work.ticket))):
            self._safely(work, Finding("agent_reported", work.ticket, agent_text=text))
