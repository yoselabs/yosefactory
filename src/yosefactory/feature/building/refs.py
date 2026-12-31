from __future__ import annotations

__all__ = ["submission_ref"]


def submission_ref(feature: str, task: str, n: int) -> str:
    return f"refs/yose/submit/{feature}/{task.rsplit('/', 1)[-1]}/{n}"
