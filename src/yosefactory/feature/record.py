from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory.feature import spec as specs
from yosefactory.feature.jsonx import Obj, flag, items, number, parse_object, strs, text

if TYPE_CHECKING:
    from collections.abc import Mapping

    from yosefactory.feature.model import Spec

__all__ = ["ENV", "Feature", "Question", "Record", "records_dir", "write_atomic"]

ENV = "YOSE_RECORDS"
_ID = re.compile(r"F-[0-9]{8}-[0-9a-f]{4}")


def records_dir(env: Mapping[str, str]) -> Path:
    if env.get(ENV):
        return Path(env[ENV])
    return Path(env.get("HOME", "~")).expanduser() / ".yose" / "records"


WHO = ("owner", "coordinator")


def _check_by(by: str) -> None:
    if by not in WHO:
        message = f"by must be one of {WHO}, not {by!r}"
        raise ValueError(message)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        Path(name).replace(path)
    finally:
        Path(name).unlink(missing_ok=True)


@dataclass(frozen=True, slots=True)
class Feature:
    id: str
    title: str = ""
    base: str = ""
    spec_revision: int = 0
    estimate_usd: float = 0.0
    planned: str = ""
    branch: str = ""
    abandoned: bool = False
    merged: bool = False
    approved_tip: str = ""


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    text: str
    options: tuple[str, ...] = ()
    cost: str = "cheap"
    answer: str = ""


def _dump(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


class Record:
    def __init__(self, root: Path, repo: str, feature: str) -> None:
        if not _ID.fullmatch(feature):
            message = f"feature id {feature!r} is not F-<yyyymmdd>-<4 hex>"
            raise ValueError(message)
        self.dir = root / "features" / repo / feature
        self.feature = feature

    def sources(self) -> list[str]:
        folder = self.dir / "source"
        return [p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.txt"))] if folder.is_dir() else []

    def say(self, words: str, *, by: str) -> str:
        _check_by(by)
        folder = self.dir / "source"
        folder.mkdir(parents=True, exist_ok=True)
        number = len(list(folder.glob("*.txt"))) + 1
        write_atomic(folder / f"{number:03d}.txt", words)
        self.note(f"source/{number:03d}", by)
        return hashlib.sha256(words.encode("utf-8")).hexdigest()

    def note(self, what: str, by: str) -> None:
        _check_by(by)
        path = self.dir / "provenance.jsonl"
        before = path.read_text(encoding="utf-8") if path.is_file() else ""
        write_atomic(path, before + json.dumps({"what": what, "by": by}, sort_keys=True) + "\n")

    def provenance(self) -> list[tuple[str, str]]:
        path = self.dir / "provenance.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line] if path.is_file() else []
        return [(str(r["what"]), str(r["by"])) for r in rows]

    def spec(self) -> Spec | None:
        path = self.dir / "spec.json"
        return specs.load(path.read_text(encoding="utf-8")) if path.is_file() else None

    def write_spec(self, spec: Spec) -> None:
        write_atomic(self.dir / "spec.json", specs.dump(spec))

    def feature_json(self) -> Feature:
        path = self.dir / "feature.json"
        if not path.is_file():
            return Feature(self.feature)
        raw = parse_object(path.read_text(encoding="utf-8"))
        return Feature(
            self.feature,
            text(raw, "title"),
            text(raw, "base"),
            int(number(raw, "spec_revision")),
            number(raw, "estimate_usd"),
            text(raw, "planned"),
            text(raw, "branch"),
            flag(raw, "abandoned"),
            flag(raw, "merged"),
            text(raw, "approved_tip"),
        )

    def write_feature(self, feature: Feature) -> None:
        raw = {k: getattr(feature, k) for k in feature.__slots__ if k != "id"}
        write_atomic(self.dir / "feature.json", _dump(raw))

    def _intent_lines(self) -> tuple[list[Obj], list[str]]:
        path = self.dir / "intents.jsonl"
        good: list[Obj] = []
        torn: list[str] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []:
            if not line.strip():
                continue
            try:
                good.append(parse_object(line))
            except ValueError:
                torn.append(line[:200])
        return good, torn

    def intents(self) -> list[Obj]:
        return self._intent_lines()[0]

    def torn_intents(self) -> list[str]:
        return self._intent_lines()[1]

    def applied(self) -> int:
        path = self.dir / "intents.applied"
        return int(path.read_text(encoding="utf-8").strip() or 0) if path.is_file() else 0

    def mark_applied(self, count: int) -> None:
        write_atomic(self.dir / "intents.applied", f"{count}\n")

    def outcomes(self) -> dict[int, Obj]:
        path = self.dir / "intents.outcomes.json"
        try:
            raw = parse_object(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except ValueError:
            return {}
        return {int(k): v for k, v in raw.items() if k.isdigit() and isinstance(v, dict)}

    def mark_outcome(self, index: int, state: str, note: str) -> None:
        done = {str(k): v for k, v in self.outcomes().items()}
        done[str(index)] = {"state": state, "note": note}
        write_atomic(self.dir / "intents.outcomes.json", _dump(done))

    def plan_text(self) -> str:
        path = self.dir / "plan.json"
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def write_plan(self, text: str) -> None:
        write_atomic(self.dir / "plan.json", text)

    def questions(self) -> list[Question]:
        path = self.dir / "questions.json"
        if not path.is_file():
            return []
        rows = items(json.loads(path.read_text(encoding="utf-8")), "questions")
        return [Question(text(q, "id"), text(q, "text"), strs(q, "options"), text(q, "cost"), text(q, "answer")) for q in rows]

    def ask(self, question: Question) -> bool:
        have = self.questions()
        if any(q.id == question.id for q in have):
            return False
        write_atomic(self.dir / "questions.json", _dump([_plain(q) for q in [*have, question]]))
        return True

    def put(self, question: Question) -> None:
        rows = [_plain(question if q.id == question.id else q) for q in self.questions()]
        if not any(q.id == question.id for q in self.questions()):
            rows.append(_plain(question))
        write_atomic(self.dir / "questions.json", _dump(rows))

    def is_open(self, question: str) -> bool:
        return any(q.id == question and not q.answer for q in self.questions())

    def answer(self, question: str, value: str, *, by: str) -> None:
        self.note(f"answer/{question}", by)
        rows = [_plain(q if q.id != question else Question(q.id, q.text, q.options, q.cost, value)) for q in self.questions()]
        write_atomic(self.dir / "questions.json", _dump(rows))


def _plain(q: Question) -> dict[str, object]:
    return {"id": q.id, "text": q.text, "options": list(q.options), "cost": q.cost, "answer": q.answer}
