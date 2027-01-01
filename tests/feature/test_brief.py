from __future__ import annotations

from typing import TYPE_CHECKING

from tests.conftest import object_dict, object_list
from yosefactory.feature.review.brief import OWNER_ONLY, brief, file_changes, read
from yosefactory.feature.verbs import ALIASES, FeatureVerbs

if TYPE_CHECKING:
    from yosefactory.feature.jsonx import Obj

FEATURE = "F-20270101-ab12"
HUNK: Obj = {
    "header": "@@ -1,2 +1,2 @@",
    "lines": [{"t": "ctx", "text": "a", "n": 1}, {"t": "del", "text": "grey", "n": 2}, {"t": "add", "text": "red", "n": 2}],
}


def _view() -> Obj:
    return {
        "id": FEATURE,
        "title": "Badge for costly runs",
        "state": "ready_for_review",
        "tip": "abc123",
        "base": "main",
        "approved": False,
        "spec": {
            "revision": 2,
            "points": [
                {"id": "A1", "text": "long", "plain": "The badge shows at twice the usual cost.", "proof_kind": "test", "status": "proven"},
                {"id": "A2", "text": "The badge is red.", "plain": "", "proof_kind": "screenshot", "status": "needs_look"},
            ],
        },
        "tasks": [
            {"key": f"{FEATURE}/T1", "title": "Compute the flag", "state": "merged", "serves": ["A1"], "run": 2, "cost": 1.234},
            {"key": f"{FEATURE}/T2", "title": "Draw the badge", "state": "merged", "serves": ["A2"], "run": 1, "cost": 0.5},
        ],
        "merges": [
            {"task": "integration", "files": [{"path": "uv.lock", "adds": 9, "dels": 9, "hunks": []}]},
            {"task": f"{FEATURE}/T2", "files": [{"path": "badge.css", "adds": 1, "dels": 1, "hunks": [{"header": "@@", "lines": []}]}]},
            {"task": f"{FEATURE}/T1", "files": [{"path": "flag.py", "adds": 4, "dels": 0, "hunks": []}]},
            {"task": f"{FEATURE}/T2", "files": [{"path": "badge.css", "adds": 1, "dels": 1, "hunks": [HUNK]}]},
        ],
        "evidence": {
            "items": [
                {
                    "acceptance": "A1",
                    "summary": "2 passed, 0 failed",
                    "artifacts": [{"path": "A1/after/run.log", "mime": "text/plain", "role": "log", "text": "2 passed in 0.38s\n"}],
                },
                {
                    "acceptance": "A2",
                    "summary": "2 pictures",
                    "artifacts": [
                        {"path": "A2/before/card.png", "mime": "image/png", "role": "before", "viewport": "390x844"},
                        {"path": "A2/after/card.png", "mime": "image/png", "role": "after", "viewport": "390x844", "label": "card"},
                    ],
                },
            ]
        },
        "findings": [{"id": "R1", "severity": "minor", "what": "threshold read per card", "file": "flag.py", "line": 3}],
        "reviewState": "done",
        "reviewVerdict": "approve",
        "reviewNote": "",
        "intents": [{"kind": "send_back", "state": "done"}],
        "review": {"comments": [{"type": "fix", "text": "make it red"}], "waivers": []},
        "questions": [],
    }


def _rows(value: object) -> list[dict[str, object]]:
    return [object_dict(item) for item in object_list(value)]


def test_the_brief_gives_an_ai_the_review_with_pictures_as_files_and_says_who_accepts() -> None:
    files = {"A2/before/card.png": "/evidence/before/card.png", "A2/after/card.png": "/evidence/after/card.png"}
    out = brief(_view(), files)
    promises = _rows(out["promises"])
    assert [(p["id"], p["says"], p["status"], p["result"]) for p in promises] == [
        ("A1", "The badge shows at twice the usual cost.", "proven", "2 passed, 0 failed"),
        ("A2", "The badge is red.", "needs_look", "2 pictures"),
    ]
    assert promises[0]["output"] == "2 passed in 0.38s\n"
    assert "output" not in promises[1]
    assert out["pictures"] == [
        {"promise": "A2", "role": "before", "file": "/evidence/before/card.png", "viewport": "390x844"},
        {"promise": "A2", "role": "after", "file": "/evidence/after/card.png", "label": "card", "viewport": "390x844"},
    ]
    first, second = _rows(out["subtasks"])
    assert (first["runs"], str(first["cost_usd"]), first["proves"]) == (2, "1.23", ["A1"])
    assert str(out["cost_usd"]) == "1.73"
    assert first["files"] == [{"path": "flag.py", "added": 4, "removed": 0}]
    assert second["files"] == [{"path": "badge.css", "added": 1, "removed": 1}]
    assert object_dict(out["ai_review"])["verdict"] == "approve"
    assert object_dict(out["earlier"])["comments"] == [{"type": "fix", "text": "make it red"}]
    assert out["owner_only"] == OWNER_ONLY
    said = str(out["text"])
    assert "Promises: 1 of 2 proven." in said
    assert "A2 [needs_look] The badge is red." in said
    assert "AI review: approve, 1 finding(s)." in said
    assert said.endswith(OWNER_ONLY)


def test_a_file_is_shown_as_the_last_merge_of_each_subtask_left_it() -> None:
    out = file_changes(_view(), "badge.css")
    assert out["changes"] == [{"subtask": f"{FEATURE}/T2", "added": 1, "removed": 1, "patch": "@@ -1,2 +1,2 @@\n a\n-grey\n+red"}]
    assert file_changes(_view(), "uv.lock")["changes"] == []


class _Source:
    def one(self, feature: str, /) -> Obj | None:
        return _view() if feature == FEATURE else None

    def files(self, _feature: str, /) -> dict[str, str]:
        return {"A2/after/card.png": "/evidence/after/card.png"}


def test_reading_a_review_finds_the_feature_or_says_it_is_not_there_and_no_command_accepts() -> None:
    source = _Source()
    assert read(source, "F-20270101-0000")["found"] is False
    assert _rows(read(source, FEATURE)["pictures"])[1]["file"] == "/evidence/after/card.png"
    assert _rows(read(source, FEATURE, "flag.py")["changes"])[0]["added"] == 4
    assert ALIASES["feature_brief"] == ("feature", "brief")
    offered = {name for name in dir(FeatureVerbs) if name.startswith("feature_")}
    assert "feature_brief" in offered
    assert not offered & {"feature_approve", "feature_accept", "feature_waive", "feature_look"}
