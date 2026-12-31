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
import shutil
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


def _tests(source: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {}
    found: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    def walk(body: Sequence[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if node.name.startswith("test"):
                    found[prefix + node.name] = node
            elif isinstance(node, ast.ClassDef):
                walk(node.body, f"{prefix}{node.name}.")
            else:  # a test under `if`, `try`, `with`, `for`, `match` is still a test
                for field in ("body", "orelse", "finalbody"):
                    walk([n for n in getattr(node, field, []) if isinstance(n, ast.stmt)], prefix)
                for handler in getattr(node, "handlers", []):
                    walk(handler.body, prefix)
                for case in getattr(node, "cases", []):
                    walk(case.body, prefix)

    walk(tree.body, "")
    return found


def test_names(source: str) -> frozenset[str]:
    """Every test function of a module, as `name` or `Class.name`, also under `if`/`try`; a module that does not parse has none."""
    return frozenset(_tests(source))


_DISABLERS = frozenset(
    {"skip", "skipif", "skipTest", "skipIf", "skipUnless", "__test__", "importorskip", "collect_ignore", "collect_ignore_glob"}
)


def _disablers(source: str) -> int:
    """How many places in a module can switch tests off without removing them (skip marks and calls, `__test__`, ignores)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return 0
    return sum(
        (isinstance(n, ast.Attribute) and n.attr in _DISABLERS) or (isinstance(n, ast.Name) and n.id in _DISABLERS) for n in ast.walk(tree)
    )


def _decorators(source: str) -> dict[str, list[str]]:
    """Give each test's decorators but its xfail marks (a fix removes those); a parametrize or fixture mark must stay as it was."""
    shown = {name: [ast.unparse(d) for d in node.decorator_list] for name, node in _tests(source).items()}
    return {name: [d for d in marks if "xfail" not in d] for name, marks in shown.items()}


def _weakened(old: str, new: str) -> list[str]:
    """List what a changed test module lost against its base: tests, their marks, or a way to switch tests off it gained."""
    lost: list[str] = []
    after = _decorators(new)
    lost.extend(f"{name} (missing)" for name in sorted(test_names(old) - after.keys()))
    lost.extend(
        f"{name} (decorators changed)"
        for name, marks in sorted(_decorators(old).items())
        if name in after and any(m not in after[name] for m in marks)
    )
    if _disablers(new) > _disablers(old):
        lost.append("a skip or __test__ switch was added")
    return lost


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
                _write_plain(self.repo, name, data)
            self.open = False

    def commit(self) -> str:
        """Commit the lowered records on their own, as the factory; returns the new HEAD."""
        names = sorted({entry.record for entry in self.entries})
        self.git(self.repo, "add", "--", *names, check=True)
        title = (
            f"Lower {len(self.entries)} recorded problem count{'s' if len(self.entries) != 1 else ''} (made by the factory, not the agent)"
        )
        body = f"The repository's own lowering tool found these problems gone; each count only fell:\n\n{describe(self.entries)}\n"
        self.git(self.repo, *_COMMITTER, "commit", "-q", "--no-verify", "--only", "-m", title, "-m", body, "--", *names, check=True)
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
        old = read_base(path)
        if old is not None and old == here.read_bytes():
            message = f"{entry.text()}: {path} is the same as at the base (a mode change or a touch is not a change)"
            raise LoweringRefused(message)
        if _gutted(path, old, here.read_bytes()):
            message = f"{entry.text()}: {path} was emptied or broken, so the tool cannot see its problems. Deleting code is not a fix"
            raise LoweringRefused(message, retry=True)
    if entries:
        _judge_tests(repo, base, git, read_base)


def _gutted(path: str, old: bytes | None, new: bytes) -> bool:
    if not old or not old.strip():
        return False
    if not new.strip():
        return True
    if not path.endswith(".py"):
        return False
    try:
        ast.parse(old.decode("utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return False
    try:
        ast.parse(new.decode("utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return True
    return False


def _judge_tests(repo: Path, base: str, git: Git, read_base: Callable[[str], bytes | None]) -> None:
    """In every test file the change modified or deleted, nothing existing may go missing or be switched off, lowered entry or not."""
    listed = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--diff-filter=DMT", "--name-only", "-z", base, "--")
    for raw in sorted(set(listed.split(b"\0")) - {b""}):
        path = raw.decode("utf-8", errors="surrogateescape")
        if not _test_file(path):
            continue
        old = read_base(path)
        here = repo / path
        now = here.read_text(encoding="utf-8", errors="replace") if here.is_file() else ""
        lost = _weakened(old.decode("utf-8", errors="replace"), now) if old else []
        if lost:
            message = (
                f"{', '.join(lost[:_SHOWN])} in {path}, which existed at the base. "
                "A deleted, renamed, moved, skipped or weakened test is not a fix; keep the test and make it pass"
            )
            raise LoweringRefused(message, retry=True)


def _write_plain(repo: Path, name: str, data: bytes) -> None:
    """Write a file as a plain file in place, never through a link a tool left there, in the file or in a folder above it."""
    path = repo / name
    for parent in reversed(path.relative_to(repo).parents[:-1]):
        folder = repo / parent
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            folder.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.is_dir():
        path.unlink() if path.is_symlink() else shutil.rmtree(path)
    path.write_bytes(data)


def _put_back(repo: Path, kept: dict[str, bytes], before: dict[str, str], after: dict[str, str], git: Git) -> None:
    for name in sorted((before.keys() | after.keys()) - {"HEAD"}):
        if before.get(name) == after.get(name):
            continue
        if name in kept:
            _write_plain(repo, name, kept[name])
        elif name in before and before[name] != "gone" and not before[name].startswith("link:"):
            continue  # unreadable at the start: nothing better to put back than what is there
        elif name not in before and git(repo, "ls-tree", "-z", "HEAD", "--", name):
            git(repo, "checkout", "-q", "HEAD", "--", name)
        else:
            path = repo / name
            if path.is_symlink() or path.is_file():
                path.unlink()


class _Index:
    """What a tool must not move: the staged state and every ref. Taken before and compared after."""

    def __init__(self, repo: Path, git: Git) -> None:
        self.repo = repo
        self.git = git
        self.refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)")
        self.staged = git(repo, "ls-files", "-s", "-z")
        self.file = repo / git(repo, "rev-parse", "--git-path", "index", check=True).decode().strip()
        self.raw = self.file.read_bytes() if self.file.is_file() else None

    def moved(self) -> str:
        if self.git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)") != self.refs:
            return "a ref (branch, tag or stash)"
        if self.git(self.repo, "ls-files", "-s", "-z") != self.staged:
            return "the staged files"
        return ""

    def restore(self) -> None:
        old = dict(line.split(" ", 1)[0:2] for line in self.refs.decode().splitlines())
        now = self.git(self.repo, "for-each-ref", "--format=%(refname)").decode().split()
        for ref in now:
            if ref not in old:
                self.git(self.repo, "update-ref", "-d", ref)
        for ref, sha in (line.split(" ") for line in self.refs.decode().splitlines()):
            self.git(self.repo, "update-ref", ref, sha)
        if self.raw is not None:
            self.file.write_bytes(self.raw)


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
    kept = {
        name: (repo / name).read_bytes()
        for name, state in before.items()
        if name != "HEAD" and state != "gone" and not state.startswith("link:") and (repo / name).is_file()
    }
    kept.update(original)
    index = _Index(repo, git)
    code = run(COMMAND)
    after = snapshot()
    try:
        entries = _accept(repo, base, code, _Seen(before, after, original, index), git)
    except LoweringRefused:
        _put_back(repo, kept, before, after, git)
        index.restore()
        raise
    return Held(repo, entries, original, git)


@dataclass(frozen=True, slots=True)
class _Seen:
    before: dict[str, str]
    after: dict[str, str]
    original: dict[str, bytes]
    index: _Index


def _accept(repo: Path, base: str, code: int | None, seen: _Seen, git: Git) -> tuple[Lowered, ...]:
    before, after, original = seen.before, seen.after, seen.original
    moved = seen.index.moved()
    if code == 0 and moved:
        message = f"the lowering tool changed {moved}; it may change only {', '.join(RECORDS)}"
        raise LoweringRefused(message)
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
