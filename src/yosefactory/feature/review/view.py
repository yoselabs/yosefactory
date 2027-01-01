from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from yosefactory.feature.gitrun import git
from yosefactory.feature.jsonx import items as rows_of
from yosefactory.feature.jsonx import text
from yosefactory.feature.reviewing import merge_help
from yosefactory.lowering import report

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from yosefactory.feature.derive import Inputs, View
    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.ports import Artifact

_NUMSTAT_FIELDS = 2
__all__ = ["INTEGRATION", "feature_view", "hunks_of", "lowered_from_git", "merge_fix_files", "merges_from_git"]

INTEGRATION = "integration"
_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$")
_TRAILER = re.compile(r"^Task: (\S+)$", re.MULTILINE)


def hunks_of(diff: str) -> list[Obj]:
    hunks: list[Obj] = []
    old = new = 0
    for line in diff.splitlines():
        found = _HUNK.match(line)
        if found:
            old, new = int(found.group(1)), int(found.group(2))
            lines: list[Obj] = []
            hunks.append({"header": line, "lines": lines})
        elif hunks and line[:1] in {" ", "+", "-"} and not line.startswith(("+++", "---")):
            current = hunks[-1]["lines"]
            if not isinstance(current, list):
                continue
            kind = {" ": "ctx", "+": "add", "-": "del"}[line[0]]
            current.append({"t": kind, "text": line[1:], "n": old if kind == "del" else new})
            old, new = old + (kind != "add"), new + (kind != "del")
    return hunks


def _files(repo: Path, parent: str, merge: str) -> list[Obj]:
    stats = git(repo, "diff", "--numstat", parent, merge).stdout.splitlines()
    files: list[Obj] = []
    for row in stats:
        adds, dels, path = row.split("\t", 2)
        diff = git(repo, "diff", "-U3", parent, merge, "--", path).stdout
        files.append(
            {"path": path, "adds": int(adds) if adds.isdigit() else 0, "dels": int(dels) if dels.isdigit() else 0, "hunks": hunks_of(diff)}
        )
    return files


_COMBINED = re.compile(r"^@@@+ .*$")
_CC_WIDTH = 2


def merge_fix_files(repo: Path, sha: str) -> list[Obj]:
    shown = git(repo, "diff-tree", "--cc", "-r", "--no-commit-id", "-p", sha).stdout
    files: list[Obj] = []
    for chunk in re.split(r"^diff --cc ", shown, flags=re.MULTILINE)[1:]:
        path, _, body = chunk.partition("\n")
        hunks: list[Obj] = []
        adds = dels = 0
        for line in body.splitlines():
            if _COMBINED.match(line):
                lines: list[Obj] = []
                hunks.append({"header": line, "lines": lines})
            elif hunks and len(line) >= _CC_WIDTH and not line.startswith(("index ", "--- ", "+++ ")):
                prefix, text = line[:_CC_WIDTH], line[_CC_WIDTH:]
                current = hunks[-1]["lines"]
                if not isinstance(current, list):
                    continue
                kind = "add" if "+" in prefix else "del" if "-" in prefix else "ctx"
                adds, dels = adds + (kind == "add"), dels + (kind == "del")
                current.append({"t": kind, "text": text, "n": 0})
        files.append({"path": path.strip(), "adds": adds, "dels": dels, "hunks": hunks})
    return files


_REVERT = re.compile(r"^Revert (\S+) from ", re.MULTILINE)


def _suffix(task: str) -> str:
    return task.rsplit("/", 1)[-1]


def _reverts(repo: Path, base: str, tip: str) -> dict[str, int]:
    order = {sha: n for n, sha in enumerate(git(repo, "rev-list", "--first-parent", "--reverse", f"{base}..{tip}").stdout.split())}
    last: dict[str, int] = {}
    for sha in git(repo, "rev-list", "--first-parent", "--no-merges", "--reverse", f"{base}..{tip}").stdout.split():
        found = _REVERT.search(git(repo, "log", "-1", "--format=%B", sha).stdout)
        if found:
            last[_suffix(found.group(1))] = order[sha]
    return last


def _fold(rows: list[Obj]) -> Obj:
    files: dict[str, Obj] = {}
    for row in rows:
        for entry in rows_of(row["files"]):
            path = str(entry["path"])
            if path in files:
                kept = files[path]
                files[path] = {
                    **kept,
                    "adds": int(str(kept["adds"])) + int(str(entry["adds"])),
                    "dels": int(str(kept["dels"])) + int(str(entry["dels"])),
                    "hunks": [*rows_of(kept["hunks"]), *rows_of(entry["hunks"])],
                }
            else:
                files[path] = entry
    fixes = [fix for row in rows for fix in rows_of(row.get("fixes", []))]
    last = rows[-1]
    return {
        "task": last["task"],
        "merge_sha": last["merge_sha"],
        "commits": sum(int(str(r["commits"])) for r in rows),
        "files": list(files.values()),
        "fixes": fixes,
        "repairs": sum(1 for r in rows if r.get("fixes")),
    }


def lowered_from_git(repo: Path, base: str, tip: str) -> list[Obj]:
    def at(commit: str, name: str) -> bytes | None:
        done = git(repo, "show", f"{commit}:{name}", check=False)
        return done.stdout.encode() if done.returncode == 0 else None

    def edits(path: str) -> tuple[int, int] | None:
        parts = git(repo, "diff", "--numstat", "--no-renames", base, tip, "--", path, check=False).stdout.split("\t")
        return (int(parts[0]), int(parts[1])) if len(parts) > _NUMSTAT_FIELDS and parts[0].isdigit() and parts[1].isdigit() else None

    return list(report.changes(lambda name: (at(base, name), at(tip, name)), edits))


def merges_from_git(repo: Path, base: str, tip: str) -> list[Obj]:
    shas = git(repo, "rev-list", "--first-parent", "--merges", "--reverse", f"{base}..{tip}").stdout.split()
    order = {sha: n for n, sha in enumerate(git(repo, "rev-list", "--first-parent", "--reverse", f"{base}..{tip}").stdout.split())}
    reverted = _reverts(repo, base, tip)
    own: dict[str, list[Obj]] = {}
    for sha in shas:
        task = _TRAILER.search(git(repo, "log", "-1", "--format=%B", sha).stdout)
        if task is None or reverted.get(_suffix(task.group(1)), -1) > order[sha]:
            continue
        parent = git(repo, "rev-parse", f"{sha}^1").stdout.strip()
        commits = git(repo, "rev-list", "--count", f"{parent}..{sha}^2").stdout.strip()
        row: Obj = {"task": task.group(1), "merge_sha": sha, "commits": int(commits or 0), "files": _files(repo, parent, sha)}
        row["fixes"] = merge_fix_files(repo, sha)
        own.setdefault(task.group(1), []).append(row)
    return [_fold(rows) for rows in own.values()]


def _point_status(inputs: Inputs, point: str) -> tuple[str, list[str]]:
    mine = [e for e in inputs.evidence if e.point == point]
    if not mine:
        return "unproven", []
    status = mine[-1].status
    return status, [f"E-{point}"]


@dataclass(frozen=True, slots=True)
class Extra:
    merges: Sequence[Obj] = ()
    review: Obj | None = None
    artifacts: Sequence[Artifact] = ()
    outcomes: Sequence[Obj] = ()
    published: Obj | None = None
    publishing: bool = False
    lowered: Sequence[Obj] = ()
    reviewer: Obj | None = None


def _published(row: Obj | None, tip: str) -> Obj:
    if not row or text(row, "tip") != tip:
        return {}
    keep = ("url", "branch", "refused", "error")
    return {k: row[k] for k in keep if k in row}


_OPEN_PROOF = frozenset({"failed", "unproven", "stale", "needs_look"})


def _can(inputs: Inputs, view: View) -> list[str]:
    can = ["comment"]
    if view.tip:
        can.append("send_back")
    if view.state == "ready_for_review" and inputs.feature.approved_tip != view.tip:
        can.append("approve")
    if view.tip and (view.unproven or any(e.status in _OPEN_PROOF for e in inputs.evidence)):
        can += ["waive", "look"]
    if any(not q.answer for q in inputs.questions):
        can.append("answer")
    return can


def _artifact(a: Artifact) -> Obj:
    out: Obj = {"path": a.path, "mime": a.mime, "role": a.role}
    for key, value in (("case", a.case), ("viewport", a.viewport), ("label", a.label), ("text", a.text)):
        if value:
            out[key] = value
    return out


def feature_view(inputs: Inputs, view: View, base: str, extra: Extra | None = None) -> Obj:
    extra = extra or Extra()
    merges, review, artifacts = extra.merges, extra.review, extra.artifacts
    spec = inputs.spec
    merged = {t.key: t for t in view.tasks if t.state == "merged"}
    shas = {e.task: e.tip for e in inputs.events if e.kind == "merged"}
    points: list[Obj] = []
    for point in spec.points if spec else ():
        status, evidence = _point_status(inputs, point.id)
        points.append(
            {
                "id": point.id,
                "text": point.text,
                "plain": point.plain or point.text,
                "decisions": list(point.decisions),
                "proof_kind": point.proof,
                "status": status,
                "evidence": evidence,
            }
        )
    items = {i.key: i for i in inputs.items}
    names = {key.rsplit("/", 1)[-1]: key for key in items}
    merges = [{**m, "task": names.get(str(m.get("task", "")), m.get("task", ""))} for m in merges]
    tasks: list[Obj] = [
        {
            "key": t.key,
            "title": items[t.key].title,
            "state": t.state,
            "serves": [label.removeprefix("serves:") for label in items[t.key].labels if label.startswith("serves:")],
            "run": t.run.n if t.run else 0,
            "merge_sha": shas.get(t.key, ""),
            "cost": t.cost_usd,
        }
        for t in view.tasks
    ]
    return {
        "id": inputs.feature.id,
        "title": spec.title if spec else "",
        "decisions": [
            {"id": d.id, "text": d.text, "mode": d.mode, "value": d.value or d.default} for d in (spec.decisions if spec else ())
        ],
        "state": view.state,
        "tip": view.tip,
        "base": base,
        "counts": {"tasks": len(view.tasks), "merged": len(merged), "stuck": len(view.stuck)},
        "spec": {"revision": spec.revision if spec else 0, "points": points},
        "tasks": tasks,
        "merges": list(merges),
        "lowered": list(extra.lowered),
        "evidence": {
            "tip": view.tip,
            "tree": view.tree,
            "items": [
                {
                    "id": f"E-{e.point}",
                    "acceptance": e.point,
                    "kind": e.kind,
                    "status": e.status,
                    "summary": e.summary,
                    "tree": e.tree,
                    "commit": view.tip,
                    "artifacts": [_artifact(a) for a in artifacts if a.point == e.point],
                }
                for e in inputs.evidence
            ],
        },
        **(extra.reviewer or {"findings": [], "reviewState": "off", "reviewVerdict": "", "reviewNote": "", "reviewUnread": []}),
        "intents": list(extra.outcomes),
        "published": _published(extra.published, view.tip),
        "publish": "on" if extra.publishing else "off",
        "can": _can(inputs, view),
        "review": review or {"comments": [], "waivers": []},
        "approved": bool(view.tip) and inputs.feature.approved_tip == view.tip,
        "merge_help": merge_help(inputs.feature.id) if view.tip and inputs.feature.approved_tip == view.tip else [],
        "questions": [{"id": q.id, "text": q.text, "options": list(q.options), "cost": q.cost} for q in inputs.questions if not q.answer],
    }
