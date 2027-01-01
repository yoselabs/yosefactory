from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from yosefactory.feature.jsonx import JsonError, items, text

if TYPE_CHECKING:
    from collections.abc import Mapping

    from yosefactory.feature.jsonx import Obj

__all__ = ["OWNER_ONLY", "Reviews", "brief", "file_changes", "read"]

OWNER_ONLY = (
    "This command only reads. Accepting the feature, waiving a promise and confirming a look are the owner's own acts on the "
    "factory page; recommend one, never claim it was done."
)
_SHOWN = ("image/", "video/")


class Reviews(Protocol):
    def one(self, feature: str, /) -> Obj | None: ...

    def files(self, feature: str, /) -> dict[str, str]: ...


_OUTPUT_MAX = 400
_PROVEN = "proven"


def _rows(value: object) -> list[Obj]:
    try:
        return items(value)
    except JsonError:
        return []


def _number(row: Obj, key: str) -> float:
    value = row.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _last_merges(view: Obj) -> dict[str, Obj]:
    return {text(m, "task"): m for m in _rows(view.get("merges")) if text(m, "task") != "integration"}


def _promises(view: Obj) -> list[Obj]:
    spec = view.get("spec")
    points = _rows(spec.get("points")) if isinstance(spec, dict) else []
    evidence = view.get("evidence")
    found = {text(e, "acceptance"): e for e in (_rows(evidence.get("items")) if isinstance(evidence, dict) else [])}
    out: list[Obj] = []
    for point in points:
        proof = found.get(text(point, "id"), {})
        logs = [text(a, "text") for a in _rows(proof.get("artifacts")) if text(a, "text")]
        row: Obj = {
            "id": text(point, "id"),
            "says": text(point, "plain") or text(point, "text"),
            "proof": text(point, "proof_kind"),
            "status": text(point, "status"),
            "result": text(proof, "summary"),
        }
        if logs:
            row["output"] = logs[-1][-_OUTPUT_MAX:]
        out.append(row)
    return out


def _pictures(view: Obj, files: Mapping[str, str]) -> list[Obj]:
    evidence = view.get("evidence")
    out: list[Obj] = []
    for item in _rows(evidence.get("items")) if isinstance(evidence, dict) else []:
        for shown in _rows(item.get("artifacts")):
            if not text(shown, "mime").startswith(_SHOWN):
                continue
            row: Obj = {"promise": text(item, "acceptance"), "role": text(shown, "role"), "file": files.get(text(shown, "path"), "")}
            row.update({key: text(shown, key) for key in ("label", "case", "viewport") if text(shown, key)})
            out.append(row)
    return out


def _subtasks(view: Obj) -> list[Obj]:
    merges = _last_merges(view)
    out: list[Obj] = []
    for task in _rows(view.get("tasks")):
        merge = merges.get(text(task, "key"), {})
        serves = task.get("serves")
        out.append(
            {
                "key": text(task, "key"),
                "title": text(task, "title"),
                "state": text(task, "state"),
                "runs": int(_number(task, "run")),
                "cost_usd": round(_number(task, "cost"), 2),
                "proves": list(serves) if isinstance(serves, list) else [],
                "files": [
                    {"path": text(f, "path"), "added": int(_number(f, "adds")), "removed": int(_number(f, "dels"))}
                    for f in _rows(merge.get("files"))
                ],
            }
        )
    return out


def _earlier(view: Obj) -> Obj:
    review = view.get("review")
    held = review if isinstance(review, dict) else {}
    return {"comments": _rows(held.get("comments")), "waivers": _rows(held.get("waivers")), "acts": _rows(view.get("intents"))}


def _said(out: Obj) -> str:
    promises = _rows(out.get("promises"))
    subtasks = _rows(out.get("subtasks"))
    proven = sum(1 for p in promises if text(p, "status") == _PROVEN)
    lines = [
        f"{text(out, 'feature')}: {text(out, 'title')}",
        f"State: {text(out, 'state')}{', accepted' if out.get('accepted') else ''}.",
        f"Promises: {proven} of {len(promises)} proven.",
        *(f"  {text(p, 'id')} [{text(p, 'status')}] {text(p, 'says')}" for p in promises),
        f"Subtasks: {len(subtasks)}, cost ${_number(out, 'cost_usd'):.2f}.",
        *(
            f"  {text(t, 'key')} [{text(t, 'state')}, {int(_number(t, 'runs'))} run(s), ${_number(t, 'cost_usd'):.2f}] {text(t, 'title')}"
            for t in subtasks
        ),
    ]
    review = out.get("ai_review")
    if isinstance(review, dict) and text(review, "verdict"):
        lines.append(f"AI review: {text(review, 'verdict')}, {len(_rows(review.get('findings')))} finding(s).")
    pictures = _rows(out.get("pictures"))
    if pictures:
        lines.append(f"Pictures: {len(pictures)}, each with a file path to open.")
    lines.append(OWNER_ONLY)
    return "\n".join(lines)


def brief(view: Obj, files: Mapping[str, str]) -> Obj:
    subtasks = _subtasks(view)
    out: Obj = {
        "feature": text(view, "id"),
        "title": text(view, "title"),
        "state": text(view, "state"),
        "tip": text(view, "tip"),
        "base": text(view, "base"),
        "accepted": bool(view.get("approved")),
        "promises": _promises(view),
        "subtasks": subtasks,
        "cost_usd": round(sum(_number(t, "cost_usd") for t in subtasks), 2),
        "ai_review": {
            "state": text(view, "reviewState"),
            "verdict": text(view, "reviewVerdict"),
            "note": text(view, "reviewNote"),
            "findings": _rows(view.get("findings")),
        },
        "pictures": _pictures(view, files),
        "earlier": _earlier(view),
        "questions": _rows(view.get("questions")),
        "owner_only": OWNER_ONLY,
    }
    out["text"] = _said(out)
    return out


def _patch(hunks: list[Obj]) -> str:
    marks = {"add": "+", "del": "-"}
    lines: list[str] = []
    for hunk in hunks:
        lines.append(text(hunk, "header"))
        lines += [marks.get(text(line, "t"), " ") + text(line, "text") for line in _rows(hunk.get("lines"))]
    return "\n".join(lines)


def file_changes(view: Obj, path: str) -> Obj:
    changes: list[Obj] = []
    for task, merge in _last_merges(view).items():
        changes += [
            {"subtask": task, "added": int(_number(f, "adds")), "removed": int(_number(f, "dels")), "patch": _patch(_rows(f.get("hunks")))}
            for f in _rows(merge.get("files"))
            if text(f, "path") == path
        ]
    return {"feature": text(view, "id"), "file": path, "changes": changes}


def read(source: Reviews, feature: str, file: str = "") -> Obj:
    view = source.one(feature)
    if view is None:
        return {"feature": feature, "found": False, "text": f"{feature}: no such feature in this repository"}
    return file_changes(view, file) if file else brief(view, source.files(feature))
