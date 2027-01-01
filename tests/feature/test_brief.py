from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.feature import verbs as feature_verbs
from yosefactory.feature.review.brief import OWNER_ONLY, brief, file_changes
from yosefactory.feature.verbs import ALIASES, FeatureVerbs

if TYPE_CHECKING:
    import pytest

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


def test_the_brief_gives_an_ai_the_review_with_pictures_as_files_and_says_who_accepts() -> None:
    files = {"A2/before/card.png": "/evidence/before/card.png", "A2/after/card.png": "/evidence/after/card.png"}
    out = brief(_view(), files)
    assert [(p["id"], p["says"], p["status"], p["result"]) for p in out["promises"]] == [
        ("A1", "The badge shows at twice the usual cost.", "proven", "2 passed, 0 failed"),
        ("A2", "The badge is red.", "needs_look", "2 pictures"),
    ]
    assert out["promises"][0]["output"] == "2 passed in 0.38s\n"
    assert "output" not in out["promises"][1]
    assert out["pictures"] == [
        {"promise": "A2", "role": "before", "file": "/evidence/before/card.png", "viewport": "390x844"},
        {"promise": "A2", "role": "after", "file": "/evidence/after/card.png", "label": "card", "viewport": "390x844"},
    ]
    first, second = out["subtasks"]
    assert (first["runs"], str(first["cost_usd"]), first["proves"]) == (2, "1.23", ["A1"])
    assert str(out["cost_usd"]) == "1.73"
    assert first["files"] == [{"path": "flag.py", "added": 4, "removed": 0}]
    assert second["files"] == [{"path": "badge.css", "added": 1, "removed": 1}]
    assert out["ai_review"]["verdict"] == "approve"
    assert out["earlier"]["comments"] == [{"type": "fix", "text": "make it red"}]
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
    def one(self, feature: str) -> Obj | None:
        return _view() if feature == FEATURE else None

    def files(self, _feature: str) -> dict[str, str]:
        return {"A2/after/card.png": "/evidence/after/card.png"}


def test_the_command_reads_and_offers_no_way_to_accept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(feature_verbs, "_source", lambda _repo: _Source())
    command = FeatureVerbs()
    assert ALIASES["feature_brief"] == ("feature", "brief")
    assert command.feature_brief("F-20270101-0000")["found"] is False
    whole = command.feature_brief(FEATURE)
    assert whole["pictures"][1]["file"] == "/evidence/after/card.png"
    assert command.feature_brief(FEATURE, file="flag.py")["changes"][0]["added"] == 4
    offered = {name for name in dir(command) if name.startswith("feature_")}
    assert not offered & {"feature_approve", "feature_accept", "feature_waive", "feature_look"}
