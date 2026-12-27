"""File-level guards for a Unity project: settings, meta files, LFS pointers, big files and the Smart Merge driver."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

from yosefactory.unity import repo
from yosefactory.unity.editor import find_project

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

ENV = {
    "PATH": os.environ.get("PATH", ""),
    "HOME": os.environ.get("HOME", ""),
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}
GUID = "0123456789abcdef0123456789abcdef"


def git(root: Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=root, check=True, env=ENV, capture_output=True, text=True).stdout


def meta(path: Path, guid: str) -> None:
    path.write_text(f"fileFormatVersion: 2\nguid: {guid}\n", encoding="utf-8")


def test_settings_must_be_force_text_with_visible_meta_files(tmp_path: Path, make_project: Callable[..., Path]) -> None:
    root = make_project(tmp_path / "p")
    project = find_project(root)
    assert len(repo.settings_problems(project)) == 2
    (root / "ProjectSettings" / "EditorSettings.asset").write_text("  m_SerializationMode: 2\n", encoding="utf-8")
    (root / "ProjectSettings" / "VersionControlSettings.asset").write_text("  m_Mode: Visible Meta Files\n", encoding="utf-8")
    assert repo.settings_problems(project) == ()


def test_meta_guard_names_missing_orphan_and_duplicate(tmp_path: Path, make_project: Callable[..., Path]) -> None:
    root = make_project(tmp_path / "p")
    assets = root / "Assets"
    meta(assets / "A.cs.meta", GUID)
    assert repo.meta_problems(find_project(root)) == ()
    (assets / "Scenes").mkdir()
    (assets / "Scenes" / "Main.unity").write_text("%YAML", encoding="utf-8")
    meta(assets / "Scenes" / "Main.unity.meta", GUID)
    meta(assets / "Gone.prefab.meta", GUID.replace("0", "1"))
    (assets / "Hidden~").mkdir()
    (assets / "Hidden~" / "skipped.txt").write_text("x", encoding="utf-8")
    (assets / "Bad.meta").write_text("nothing", encoding="utf-8")
    (assets / "Bad").write_text("x", encoding="utf-8")
    problems = "\n".join(repo.meta_problems(find_project(root)))
    assert "Assets/Scenes: no .meta file" in problems
    assert "Assets/Gone.prefab.meta: its asset is gone" in problems
    assert "Assets/Scenes/Main.unity.meta: guid already used by Assets/A.cs.meta" in problems
    assert "Assets/Bad.meta: no guid" in problems
    assert "Hidden" not in problems


def test_lfs_pointers_and_oversized_files_are_found_in_a_real_repo(tmp_path: Path, make_project: Callable[..., Path]) -> None:
    root = make_project(tmp_path / "p")
    git(root, "init", "-q", "-b", "main")
    (root / ".gitattributes").write_text("*.psd filter=lfs diff=lfs merge=lfs -text\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    (root / "Assets" / "tex.png").write_text("version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 9\n", encoding="utf-8")
    (root / "Assets" / "big.bin").write_bytes(b"\0" * 4096)
    (root / "Assets" / "art.psd").write_bytes(b"\0" * 4096)
    (root / "Assets" / "small.txt").write_text("x", encoding="utf-8")
    git(root, "-c", "filter.lfs.clean=cat", "-c", "filter.lfs.smudge=cat", "-c", "filter.lfs.required=false", "add", ".")
    git(root, "commit", "-qm", "change")
    project = find_project(root)
    assert repo.lfs_pointers(project) == ("Assets/tex.png",)
    assert any("still a Git LFS pointer" in line for line in repo.preflight(project))
    assert repo.oversized(root, "HEAD~1", 1024) == ("Assets/big.bin: 0 MB and not in Git LFS",)
    assert repo.oversized(root, "no-such-ref", 1024) == ()


def test_merge_driver_is_found_in_the_bundle_and_set_in_the_clone(tmp_path: Path) -> None:
    binary = tmp_path / "Unity.app" / "Contents" / "MacOS" / "Unity"
    binary.parent.mkdir(parents=True)
    binary.write_text("", encoding="utf-8")
    assert repo.merge_tool(binary) is None
    tool = tmp_path / "Unity.app" / "Contents" / "Helpers" / "UnityYAMLMerge"
    tool.parent.mkdir()
    tool.write_text("", encoding="utf-8")
    assert repo.merge_tool(binary) == tool
    root = tmp_path / "r"
    root.mkdir()
    git(root, "init", "-q")
    repo.install_merge_driver(root, tool)
    assert git(root, "config", "merge.unityyamlmerge.driver").strip() == f"'{tool}' merge -h -p --force --fallback none %O %B %A %A"
    assert repo.attributes_missing(root) == repo.ATTRIBUTES
    (root / ".gitattributes").write_text("\n".join(repo.ATTRIBUTES[:3]) + "\n", encoding="utf-8")
    assert repo.attributes_missing(root) == ("*.meta merge=unityyamlmerge",)
