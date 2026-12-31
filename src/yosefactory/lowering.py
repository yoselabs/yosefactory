"""Lowering of recorded problem counts, by the factory and never by an agent.

A repository's gate freezes the problems it already has in record files (`.config/constructs.json`, `.config/escapes.json`,
`.config/rule-floor.json`): one count per rule and file, and a count may only fall. When an agent really fixes a recorded
problem, the record must fall with it, but agents may not touch `.config`. So the factory runs the repository's own lowering
tool (`blueprint gate lower`) itself, after the agent's step and before the check that judges the result, and accepts only
what this module can prove is a plain lowering:

- the tool changed nothing but the record files, and none of them was created or deleted;
- every entry fell or was removed; none rose, none is new (a moved entry is a new key, so a move is refused);
- every entry that fell belongs to a file the agent's change touched, and that file still exists;
- in a test file, no test that existed at the base is missing now (a deleted or renamed test is not a fix).

Anything else is refused with the reason and the records are put back. A pass is then committed on its own, by the factory.
"""

from __future__ import annotations

import ast
import json
import posixpath
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = ["COMMAND", "RECORDS", "Held", "Lowered", "LoweringRefused", "apply", "describe", "section", "test_names"]

RECORDS = (".config/constructs.json", ".config/escapes.json", ".config/rule-floor.json")
COMMAND = ("uv", "run", "blueprint", "gate", "lower", "--repo", ".")
AUTHOR = "yose-factory"
_SHOWN = 3
_COMMITTER = (
    "-c",
    f"user.name={AUTHOR}",
    "-c",
    "user.email=factory@yose.invalid",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "commit.gpgsign=false",
)

type Git = Callable[..., bytes]
type Snapshot = Callable[[], dict[str, str]]
type Run = Callable[[tuple[str, ...]], int | None]


class LoweringRefused(Exception):  # noqa: N818 - a refusal, named for what it says
    """The lowering was not accepted; the records are as they were. `retry`: the agent's own change caused it, so it may fix it."""

    def __init__(self, reason: str, *, retry: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry = retry


@dataclass(frozen=True, slots=True)
class Lowered:
    record: str
    key: str
    before: int
    after: int | None

    @property
    def path(self) -> str:
        return self.key.split(" ", 1)[1]

    def text(self) -> str:
        return f"{self.record}: {self.key}: {self.before} -> {'removed' if self.after is None else self.after}"


def describe(entries: Sequence[Lowered]) -> str:
    return "\n".join(f"- {entry.text()}" for entry in entries)


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            message = f"the key {key!r} is listed twice"
            raise ValueError(message)
        found[key] = value
    return found


def read_record(name: str, data: bytes) -> dict[str, int]:
    try:
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    except (UnicodeDecodeError, ValueError) as exc:
        message = f"{name} is not readable JSON ({exc})"
        raise LoweringRefused(message) from exc
    if not isinstance(raw, dict):
        message = f"{name} is not a JSON object"
        raise LoweringRefused(message)
    fields: dict[str, object] = raw
    found: dict[str, int] = {}
    for key, value in fields.items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 0 or " " not in key:
            message = f"{name}: {key!r} is not a count of a rule in a file"
            raise LoweringRefused(message)
        found[key] = value
    return found


def compare(name: str, before: dict[str, int], after: dict[str, int]) -> tuple[Lowered, ...]:
    for key, count in after.items():
        if key not in before:
            message = f"{name}: {key!r} is a new entry; a record only ever shrinks (a moved or renamed entry counts as new)"
            raise LoweringRefused(message)
        if count > before[key]:
            message = f"{name}: {key!r} rose from {before[key]} to {count}"
            raise LoweringRefused(message)
    return tuple(Lowered(name, key, count, after.get(key)) for key, count in before.items() if after.get(key) != count)


def _clean(path: str) -> bool:
    return bool(path) and not path.startswith("/") and posixpath.normpath(path) == path and not path.startswith("../")


def _test_file(path: str) -> bool:
    pure = PurePosixPath(path)
    return pure.suffix == ".py" and (pure.name.startswith("test_") or pure.stem.endswith("_test") or "tests" in pure.parts[:-1])


def test_names(source: str) -> frozenset[str]:
    """Every test function of a module, as `name` or `Class.name`; a module that does not parse has none."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return frozenset()
    found: set[str] = set()

    def walk(body: Sequence[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test"):
                found.add(prefix + node.name)
            elif isinstance(node, ast.ClassDef):
                walk(node.body, f"{prefix}{node.name}.")

    walk(tree.body, "")
    return frozenset(found)


def section(read: Callable[[str], tuple[bytes | None, bytes | None]]) -> str:
    """Give the pull-request text on what the records say now against the base, computed from the files, never from a commit message."""
    lines: list[str] = []
    for name in RECORDS:
        old, new = read(name)
        if old == new:
            continue
        if old is None or new is None:
            lines.append(f"- {name}: CREATED OR DELETED; the owner decides this")
            continue
        try:
            lines.extend(f"- {entry.text()}" for entry in compare(name, read_record(name, old), read_record(name, new)))
        except LoweringRefused as refused:
            lines.append(f"- {name}: CHANGED, NOT AS A PLAIN LOWERING ({refused.reason}); the owner decides this")
    if not lines:
        return ""
    head = (
        "## Recorded problem counts lowered\n\n"
        "The factory's own lowering, outside the agent's step; each count only fell, as the repository's own tools report.\n\n"
    )
    return head + "\n".join(lines) + "\n"


@dataclass(slots=True)
class Held:
    """A lowering applied to the working tree and not yet committed. Commit it when the gate passes; revert it otherwise."""

    repo: Path
    entries: tuple[Lowered, ...]
    original: dict[str, bytes]
    git: Git
    open: bool = True

    def revert(self) -> None:
        if self.open:
            for name, data in self.original.items():
                (self.repo / name).write_bytes(data)
            self.open = False

    def commit(self) -> str:
        """Commit the lowered records on their own, as the factory; returns the new HEAD."""
        names = sorted({entry.record for entry in self.entries})
        self.git(self.repo, "add", "--", *names, check=True)
        title = (
            f"Lower {len(self.entries)} recorded problem count{'s' if len(self.entries) != 1 else ''} (made by the factory, not the agent)"
        )
        body = f"The repository's own lowering tool found these problems gone; each count only fell:\n\n{describe(self.entries)}\n"
        self.git(self.repo, *_COMMITTER, "commit", "-q", "--no-verify", "-m", title, "-m", body, check=True)
        self.open = False
        return self.git(self.repo, "rev-parse", "HEAD", check=True).decode().strip()


def _at(git: Git, repo: Path, base: str, path: str) -> bytes | None:
    if not git(repo, "ls-tree", "-z", base, "--", path):
        return None
    return git(repo, "show", "--no-textconv", f"{base}:{path}", check=True)


def _touched(git: Git, repo: Path, base: str) -> set[str]:
    listed = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--diff-filter=ACMRT", "--name-only", "-z", base, "--")
    others = git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    return {raw.decode("utf-8", errors="surrogateescape") for raw in (listed + others).split(b"\0") if raw}


def _judge(entries: Sequence[Lowered], repo: Path, base: str, git: Git, read_base: Callable[[str], bytes | None]) -> None:
    touched = _touched(git, repo, base)
    for entry in entries:
        path = entry.path
        if not _clean(path):
            message = f"{entry.text()}: not a path inside the repository"
            raise LoweringRefused(message)
        if path in RECORDS:
            message = f"{entry.text()}: the records do not count their own files"
            raise LoweringRefused(message)
        here = repo / path
        if here.is_symlink() or not here.is_file():
            message = f"{entry.text()}: the file is gone, renamed or not a plain file. Deleting or moving code is not a fix; put it back"
            raise LoweringRefused(message, retry=True)
        if path not in touched:
            message = (
                f"{entry.text()}: this change did not touch {path}, so its count is stale on its own at the base commit. "
                "The owner lowers it; nothing here can"
            )
            raise LoweringRefused(message)
        if _test_file(path):
            old = read_base(path)
            missing = (
                sorted(test_names(old.decode("utf-8", errors="replace")) - test_names(here.read_text(encoding="utf-8", errors="replace")))
                if old
                else []
            )
            if missing:
                message = (
                    f"{entry.text()}: {', '.join(missing[:_SHOWN])} existed at the base and is not in {path} now. "
                    "A deleted, renamed or moved test is not a fix; keep the test and make it pass"
                )
                raise LoweringRefused(message, retry=True)


def _put_back(repo: Path, original: dict[str, bytes], before: dict[str, str], after: dict[str, str], git: Git) -> None:
    for name in sorted((before.keys() | after.keys()) - {"HEAD"}):
        if before.get(name) == after.get(name):
            continue
        if name in original:
            (repo / name).write_bytes(original[name])
        elif git(repo, "ls-tree", "-z", "HEAD", "--", name):
            git(repo, "checkout", "-q", "HEAD", "--", name)
        else:
            (repo / name).unlink(missing_ok=True)


def apply(repo: Path, *, base: str, run: Run, git: Git, snapshot: Snapshot) -> Held:
    """Run the lowering tool in the working tree and keep its result only if it is a plain lowering (see the module text)."""
    original: dict[str, bytes] = {}
    for name in RECORDS:
        path = repo / name
        if path.is_symlink():
            message = f"{name} is a link"
            raise LoweringRefused(message)
        if path.is_file():
            original[name] = path.read_bytes()
    before = snapshot()
    code = run(COMMAND)
    after = snapshot()
    try:
        entries = _accept(repo, base, code, (before, after, original), git)
    except LoweringRefused:
        _put_back(repo, original, before, after, git)
        raise
    return Held(repo, entries, original, git)


def _accept(
    repo: Path, base: str, code: int | None, seen: tuple[dict[str, str], dict[str, str], dict[str, bytes]], git: Git
) -> tuple[Lowered, ...]:
    before, after, original = seen
    if code != 0:
        message = f"the lowering tool did not finish ({'ran past its limit' if code is None else f'exit {code}'}); nothing was lowered"
        raise LoweringRefused(message)
    if before.get("HEAD") != after.get("HEAD"):
        message = "the lowering tool moved HEAD"
        raise LoweringRefused(message)
    moved = sorted(name for name in (before.keys() | after.keys()) - {"HEAD"} if before.get(name) != after.get(name))
    strays = [name for name in moved if name not in RECORDS]
    if strays:
        message = f"the lowering tool changed {', '.join(strays[:5])}; it may change only {', '.join(RECORDS)}"
        raise LoweringRefused(message)
    entries: list[Lowered] = []
    for name in moved:
        if name not in original or after.get(name) == "gone" or (repo / name).is_symlink():
            message = f"the lowering tool created or deleted {name}; it may only lower what is there"
            raise LoweringRefused(message)
        base_text = _at(git, repo, base, name)
        if base_text is None or base_text != original[name]:
            message = f"{name} differs from the base commit before the lowering; the owner decides it"
            raise LoweringRefused(message)
        entries.extend(compare(name, read_record(name, base_text), read_record(name, (repo / name).read_bytes())))
    _judge(entries, repo, base, git, lambda path: _at(git, repo, base, path))
    return tuple(entries)
