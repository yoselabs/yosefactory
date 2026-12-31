from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

from yosefactory.feature import receipts
from yosefactory.feature.intents import IntentError, comments_of, unshown_of
from yosefactory.feature.jsonx import items, number, text
from yosefactory.feature.record import Question
from yosefactory.feature.shaping import steps

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.ports import Evidence
    from yosefactory.feature.record import Record

__all__ = ["REVIEW_BASE", "apply_intents", "is_review", "merge_help", "outcomes_of", "owner_overrides", "placeholder", "review_of"]

REVIEW_BASE = 100
_ONE_COMMENT = 100
_TITLE = 70


def is_review(key: str) -> bool:
    tail = key.rsplit("/", 1)[-1]
    return tail[1:].isdigit() and int(tail[1:]) >= REVIEW_BASE


def placeholder(key: str) -> str:
    return f"Address review comment {key.rsplit('/', 1)[-1]}; the comment itself is in the owner's private record."


def _unshown(row: Obj) -> list[str]:
    try:
        return unshown_of(row)
    except IntentError:
        return []


def merge_help(feature: str) -> list[str]:
    branch = f"yose/feature/{feature}"
    return [
        "The factory merges nothing into main. To merge this feature yourself:",
        f"  git push origin refs/yose/feature/{feature}:refs/heads/{branch}",
        f"  gh pr create --base main --head {branch}",
        "  then merge the pull request when you are satisfied",
    ]


def _comment_task(feature: str, number: int, comment: Obj) -> Obj:
    where = " ".join(p for p in (str(comment.get("layer", "")), text(comment, "ref")) if p)
    words = text(comment, "text").strip()
    return {
        "key": f"T{number}",
        "title": f"Review comment{(' on ' + where) if where else ''}: {words[:_TITLE]}",
        "size": "s",
        "serves": [],
        "touches": [],
        "needs": [],
        "brief": f"The owner reviewed feature {feature} and asked for a {text(comment, 'type')}"
        f"{(' at ' + where) if where else ''}:\n{words}\n"
        "Make that change, keep every check green, and add or update the test that shows it.",
    }


def _send_back(record: Record, index: int, row: Obj) -> bool:
    rows: list[Obj] = items(json.loads(record.plan_text()), "plan") if record.plan_text() else []
    have = {text(r, "key") for r in rows}
    comments = comments_of(row)
    fresh = [_comment_task(record.feature, REVIEW_BASE * (index + 1) + n, c) for n, c in enumerate(comments, start=1)]
    added = [r for r in fresh if text(r, "key") not in have]
    if added:
        record.write_plan(json.dumps([*rows, *added], indent=2, sort_keys=True) + "\n")
    return bool(added)


def apply_intents(record: Record, tip: str, state: str) -> tuple[list[str], bool]:
    did: list[str] = []
    refile = False
    moved = False
    rows = record.intents()
    torn = record.torn_intents()
    sorry = f"{len(torn)} line(s) of your review intents were unreadable and set aside: {torn[0] if torn else ''}"
    if torn and record.ask(Question("intents-torn", sorry, (), "cheap")):
        did.append("ask:intents-torn")
    for index in range(record.applied(), len(rows)):
        row = rows[index]
        kind = text(row, "kind")
        if kind == "send_back":
            refile = _send_back(record, index, row) or refile
            record.write_feature(replace(record.feature_json(), approved_tip=""))
            did.append(f"send_back:{index}")
            moved = True
            record.mark_outcome(index, "applied", "sent back: the changes you asked for are being made")
        elif kind == "approve":
            seen = text(row, "tip")
            if state == "ready_for_review" and tip and seen == tip and not moved:
                record.write_feature(replace(record.feature_json(), approved_tip=tip))
                receipts.accept(record, tip, _unshown(row), number(row, "at"))
                did.append(f"approve:{tip[:12]}")
                record.mark_outcome(index, "applied", f"accepted at {tip[:12]}")
            else:
                did.append(f"approve-refused:{index}")
                why = (
                    "you sent changes back after looking, so the tip you saw is out of date"
                    if moved
                    else "the feature changed since you looked"
                    if state == "ready_for_review"
                    else f"the feature was not ready for review ({state})"
                )
                record.mark_outcome(index, "refused", why)
        elif kind == "answer":
            steps.answer(record, text(row, "question"), text(row, "value"), by="owner")
            did.append(f"answer:{text(row, 'question')}")
            record.mark_outcome(index, "applied", "answered")
        else:
            record.mark_outcome(index, "applied", f"{kind} recorded")
        record.mark_applied(index + 1)
    return did, refile


def owner_overrides(evidence: Sequence[Evidence], record: Record, tip: str = "") -> list[Evidence]:
    waived: dict[str, str] = {}
    looked: dict[str, str] = {}
    for row in record.intents():
        point = text(row, "point")
        if not tip or text(row, "tip") != tip:
            continue
        if text(row, "kind") == "waive":
            waived[point] = text(row, "text")
        elif text(row, "kind") == "look":
            looked[point] = text(row, "text")
    out: list[Evidence] = []
    for e in evidence:
        if e.point in looked and e.status in {"needs_look", "unproven", "stale"}:
            out.append(replace(e, status="proven", summary=f"looked at by the owner: {looked[e.point]}"[:300]))
        elif e.point in waived and e.status != "proven":
            out.append(replace(e, status="waived", summary=f"waived by the owner: {waived[e.point]}"[:300]))
        else:
            out.append(e)
    return out


def review_of(record: Record, done: Collection[str] = (), tip: str = "") -> dict[str, list[Obj]]:
    comments: list[Obj] = []
    waivers: list[Obj] = []
    for index, row in enumerate(record.intents()):
        kind, at = text(row, "kind"), float(str(row.get("at", 0)) or 0)
        if kind in {"waive", "look"}:
            shown = "looked" if kind == "look" else "waived"
            seen = text(row, "tip")
            waivers.append(
                {
                    "point": text(row, "point"),
                    "text": text(row, "text"),
                    "at": at,
                    "kind": shown,
                    "tip": seen,
                    "current": bool(tip) and seen == tip,
                }
            )
        elif kind == "send_back":
            for n, c in enumerate(comments_of(row), start=1):
                layer = str(c.get("layer", "1"))
                anchor = {"layer": int(layer) if layer.isdigit() else 1, "ref": text(c, "ref")}
                task = f"T{REVIEW_BASE * (index + 1) + n}"
                comments.append(
                    {
                        "id": f"c{at}-{n}",
                        "anchor": anchor,
                        "type": text(c, "type"),
                        "text": text(c, "text"),
                        "at": at,
                        "task": task,
                        "done": task in done,
                    }
                )
    return {"comments": comments, "waivers": waivers}


def outcomes_of(record: Record) -> list[Obj]:
    done = record.outcomes()
    applied = record.applied()
    out: list[Obj] = []
    for index, row in enumerate(record.intents()):
        seen = done.get(index)
        state = text(seen, "state") if seen else ("pending" if index >= applied else "applied")
        out.append(
            {"index": index, "kind": text(row, "kind"), "at": row.get("at", 0), "state": state, "note": text(seen, "note") if seen else ""}
        )
    return out
