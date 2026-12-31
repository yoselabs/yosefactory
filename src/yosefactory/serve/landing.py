from __future__ import annotations

import json
import subprocess
import threading
import time
import tomllib
from typing import TYPE_CHECKING

from yosefactory.git_env import for_repo
from yosefactory.serve.sources import Row, num, text

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

__all__ = ["Pulls", "gh_pulls", "landing", "needs"]

type Pulls = Callable[[int], Row | None]

_SENT_BACK = ("conflict", "red", "base_red", "moved", "rejected", "refused")
_TITLE = 80


def _number(change: str) -> int | None:
    return int(change[1:]) if change.startswith("#") and change[1:].isascii() and change[1:].isdigit() else None


def _policy(repo: Path) -> tuple[bool, str]:
    try:
        table = tomllib.loads((repo / "yose.toml").read_text(encoding="utf-8")).get("land", {})
    except (OSError, ValueError):
        return False, "main"
    if not isinstance(table, dict):
        return False, "main"
    target = table.get("target")
    return table.get("enabled") is True, target if isinstance(target, str) and target else "main"


_TITLED = 10


def landing(repo: Path, log: Sequence[Row], pulls: Pulls | None) -> Row:
    newest: dict[int, Row] = {}
    undone: set[str] = set()
    for line in log:
        change, state = text(line, "change"), text(line, "state")
        if change.startswith("undo ") and state == "landed":
            undone.add(change[5:])
            continue
        number = _number(change)
        again = state == "rejected" and number in newest and text(newest[number], "state") == "landed"
        if number is not None and state not in {"off", "busy"} and not again:
            newest[number] = line
    newest_numbers = set(sorted(newest, reverse=True)[:_TITLED])
    items = [
        item
        for number, line in newest.items()
        if (item := _item(number, line, undone, pulls if number in newest_numbers or text(line, "state") == "held" else None)) is not None
    ]
    enabled, target = _policy(repo)
    return {"enabled": enabled, "target": target, "items": sorted(items, key=lambda i: -float(str(i["since"])))}


def _item(number: int, line: Row, undone: set[str], pulls: Pulls | None) -> Row | None:
    state, sha = text(line, "state"), text(line, "sha")
    item: Row = {"pr": number, "title": f"Pull request {number}", "head": text(line, "head")[:10], "since": num(line, "at") or 0.0}
    seen = pulls(number) if pulls is not None else None
    if seen is not None:
        item |= {"title": text(seen, "title")[:_TITLE] or item["title"], "url": text(seen, "url")}
    if state == "landed":
        item |= {"state": "undone" if any(sha.startswith(u) for u in undone) else "landed", "landedSha": sha[:12]}
    elif state == "held" and seen is not None and seen.get("merged") is True:
        item |= {"state": "landed", "detail": "merged by you on GitHub"}
    elif state == "held" and seen is not None and seen.get("state") == "closed":
        item |= {"state": "sent_back", "reason": "rejected", "detail": "closed on GitHub"}
    elif state == "held":
        item |= {"state": "held", "heldFor": [str(r) for r in _list(line.get("reasons"))]}
    elif state in _SENT_BACK:
        detail = text(line, "detail") or ", ".join(str(r) for r in _list(line.get("reasons")))
        item |= {"state": "sent_back", "reason": state, "detail": detail[-300:]}
    else:
        return None
    return item


def needs(state: Row) -> list[Row]:
    out: list[Row] = []
    for item in _list(state.get("items")):
        if isinstance(item, dict) and item.get("state") == "held":
            why = "; ".join(str(r) for r in _list(item.get("heldFor"))) or "the landing policy holds it"
            out.append(
                {
                    "id": f"land-{item['pr']}",
                    "run": "",
                    "kind": "gate",
                    "prompt": f"{item['title']} waits for you to merge it on GitHub ({why}).",
                    "options": [],
                    "since": item["since"],
                    "url": item.get("url", ""),
                }
            )
    return out


def _list(value: object) -> list[object]:
    return list(value) if isinstance(value, (list, tuple)) else []


def gh_pulls(repo: Path, *, every: float = 60.0, clock: Callable[[], float] = time.monotonic) -> Pulls:
    kept: dict[int, Row | None] = {}
    asked: dict[int, float] = {}
    lock = threading.Lock()

    def fetch(number: int) -> None:
        try:
            done = subprocess.run(
                ("gh", "api", f"repos/{{owner}}/{{repo}}/pulls/{number}"),
                cwd=repo,
                env=for_repo(),
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            found = json.loads(done.stdout) if done.returncode == 0 else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            found = None
        if isinstance(found, dict):
            pull: Row = found
            kept[number] = {
                "state": str(pull.get("state", "")),
                "merged": pull.get("merged") is True,
                "title": str(pull.get("title", "")),
                "url": str(pull.get("html_url", "")),
            }

    def ask(number: int) -> Row | None:
        now = clock()
        with lock:
            due = number not in asked or now - asked[number] >= every
            if due:
                asked[number] = now
        if due:
            threading.Thread(target=fetch, args=(number,), daemon=True).start()
        return kept.get(number)

    return ask
