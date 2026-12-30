"""Checks on a Unity project's files that need no Editor: serialization settings, meta files, LFS pointers, big files, Smart Merge."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory.git_env import for_repo

if TYPE_CHECKING:
    from collections.abc import Callable

    from yosefactory.unity.editor import Project

__all__ = ["ATTRIBUTES", "attributes_missing", "install_merge_driver", "lfs_pointers", "merge_tool", "meta_problems", "oversized"]
__all__ += ["preflight", "settings_problems"]

# Scenes, prefabs and other YAML assets go through Unity's Smart Merge; the driver itself is set per clone by `install_merge_driver`.
ATTRIBUTES = tuple(f"*.{ext} merge=unityyamlmerge" for ext in ("unity", "prefab", "asset", "meta"))
_GUID = re.compile(r"^guid:\s*([0-9a-f]{32})", re.MULTILINE)
_POINTER = "version https://git-lfs.github.com/spec/v1"
_SHOWN = 50

type Run = Callable[[tuple[str, ...], Path], tuple[int, str]]


def _run(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
    done = subprocess.run(argv, cwd=cwd, env=for_repo(), check=False, capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr


def settings_problems(project: Project) -> tuple[str, ...]:
    """What stops text merges of scenes and prefabs: assets not serialized as text, or meta files hidden."""
    out: list[str] = []
    wanted = (("EditorSettings.asset", "m_SerializationMode: 2", "Asset Serialization must be Force Text"),)
    wanted += (("VersionControlSettings.asset", "m_Mode: Visible Meta Files", "Version Control mode must be Visible Meta Files"),)
    for name, needle, why in wanted:
        try:
            text = (project.root / "ProjectSettings" / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if needle not in text:
            out.append(f"ProjectSettings/{name}: {why}")
    return tuple(out)


def _visible(name: str) -> bool:
    return not (name.startswith(".") or name.endswith(("~", ".tmp")) or name == "cvs")  # what Unity itself skips


def meta_problems(project: Project, *, shown: int = _SHOWN) -> tuple[str, ...]:
    """Assets without a ``.meta``, ``.meta`` files without an asset, and GUIDs used twice, under ``Assets``; at most ``shown``."""
    out: list[str] = []
    seen: dict[str, str] = {}
    assets = project.root / "Assets"
    for folder, dirs, files in os.walk(assets):
        dirs[:] = sorted(d for d in dirs if _visible(d))
        names = {*dirs, *(f for f in files if _visible(f))}
        here = Path(folder)
        for name in sorted(names):
            rel = (here / name).relative_to(project.root).as_posix()
            if not name.endswith(".meta"):
                if f"{name}.meta" not in names:
                    out.append(f"{rel}: no .meta file")
                continue
            if name.removesuffix(".meta") not in names:
                out.append(f"{rel}: its asset is gone")
            found = _GUID.search((here / name).read_text(encoding="utf-8", errors="replace"))
            if found is None:
                out.append(f"{rel}: no guid")
            elif found.group(1) in seen:
                out.append(f"{rel}: guid already used by {seen[found.group(1)]}")
            else:
                seen[found.group(1)] = rel
    return tuple(out[:shown])


def lfs_pointers(project: Project, *, run: Run = _run) -> tuple[str, ...]:
    """Tracked files under the project that are still Git LFS pointers: Unity would import the pointer text as the asset."""
    code, out = run(("git", "grep", "-lI", "-e", f"^{_POINTER}", "--", "."), project.root)
    return tuple(sorted(out.splitlines())) if code == 0 else ()


def oversized(repo: Path, base: str, limit_bytes: int, *, run: Run = _run) -> tuple[str, ...]:
    """Files added or changed since ``base`` that are larger than the limit and not stored in Git LFS."""
    code, names = run(("git", "diff", "--name-only", "--diff-filter=AM", f"{base}...HEAD"), repo)
    if code != 0:
        return ()
    out: list[str] = []
    for name in names.splitlines():
        path = repo / name
        if (
            path.is_file()
            and path.stat().st_size > limit_bytes
            and "filter: lfs" not in run(("git", "check-attr", "filter", "--", name), repo)[1]
        ):
            out.append(f"{name}: {path.stat().st_size // (1024 * 1024)} MB and not in Git LFS")
    return tuple(out)


def merge_tool(editor_binary: Path) -> Path | None:
    """``UnityYAMLMerge`` inside the Editor bundle of ``editor_binary``: ``Contents/Helpers`` (Unity 6.7 docs) or ``Contents/Tools``."""
    contents = editor_binary.parent.parent
    return next((p for p in (contents / "Helpers" / "UnityYAMLMerge", contents / "Tools" / "UnityYAMLMerge") if p.is_file()), None)


def install_merge_driver(repo: Path, tool: Path, *, run: Run = _run) -> None:
    """Set Smart Merge as the ``unityyamlmerge`` merge driver in this clone's git config (its path depends on the Editor version).

    Headless with no fallback tool: it writes no conflict markers, so a non-zero exit is the only sign of a conflict and git
    reports the file as conflicted. Arguments are base, theirs, ours, output.
    """
    driver = f"'{tool}' merge -h -p --force --fallback none %O %B %A %A"
    for key, value in (("name", "Unity Smart Merge"), ("driver", driver), ("recursive", "binary")):
        run(("git", "config", f"merge.unityyamlmerge.{key}", value), repo)


def attributes_missing(repo: Path) -> tuple[str, ...]:
    """The ``ATTRIBUTES`` lines the repo's ``.gitattributes`` lacks; without them the merge driver is never asked."""
    try:
        have = {" ".join(line.split()) for line in (repo / ".gitattributes").read_text(encoding="utf-8").splitlines()}
    except OSError:
        have = set()
    return tuple(line for line in ATTRIBUTES if line not in have)


def preflight(project: Project, *, run: Run = _run) -> tuple[str, ...]:
    """Every file-level problem that should stop a run before an Editor starts."""
    pointers = tuple(f"{name}: still a Git LFS pointer (run `git lfs pull`)" for name in lfs_pointers(project, run=run))
    return (*settings_problems(project), *meta_problems(project), *pointers)
