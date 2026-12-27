"""Read a repository, run nothing, and say how it is installed, built and tested, with the file each answer came from.

The repository's own task runner (a justfile or Makefile recipe) wins over the language's usual command: it is what the
maintainers and their CI run. The usual command is kept as an alternative, and a person can override any of the three.
"""

from __future__ import annotations

import re
import shlex
import shutil
from dataclasses import replace
from typing import TYPE_CHECKING

from yosefactory.onboard.ecosystems import RULES, Proposal
from yosefactory.onboard.model import Command, Detection

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["detect", "override"]

_JUSTFILES = ("justfile", "Justfile", ".justfile")
_MAKEFILES = ("Makefile", "makefile", "GNUmakefile")
_RECIPE = re.compile(r"^@?([A-Za-z_][\w-]*)(?:\s+[^:]*)?:(?!=)")  # parameters may have defaults: `test filter='':`
_TARGET = re.compile(r"^([A-Za-z0-9_][\w.-]*(?:[ \t]+[A-Za-z0-9_][\w.-]*)*)[ \t]*:(?!:?=)")
_IMPORT = re.compile(r"^import\??\s+['\"]([^'\"]+)['\"]")
_RUN = re.compile(r"^(\s*)(?:-\s*)?run:\s*(.*)$")
_TESTISH = re.compile(r"\b(test|tests|pytest|tox|nox|check|jest|vitest|mocha|rspec|phpunit|just|make|mvn|mvnw|gradle|gradlew)\b")
_INSTALL = ("bootstrap", "install", "setup", "deps")
_MARKERS = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "Gemfile", "composer.json")
_CI_LINES = 12


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _just_recipes(file: Path, seen: set[Path]) -> set[str]:
    if file in seen or len(seen) > 20:
        return set()
    seen.add(file)
    names: set[str] = set()
    for line in _read(file).splitlines():
        imported = _IMPORT.match(line)
        if imported:
            names |= _just_recipes((file.parent / imported.group(1)).resolve(), seen)
        recipe = _RECIPE.match(line)
        if recipe and recipe.group(1) not in {"set", "import", "export", "alias", "mod"}:
            names.add(recipe.group(1))
    return names


def _task_runner(root: Path) -> tuple[tuple[str, ...], str, set[str], tuple[str, ...]]:
    """The repo's task runner as (argv prefix, file name, recipe names, test recipe names in order of preference)."""
    for name in _JUSTFILES:
        if (root / name).is_file():
            through_uv = "rust-just" in _read(root / "uv.lock")
            prefix = ("uv", "run", "just") if through_uv else ("just",)
            return prefix, name, _just_recipes((root / name).resolve(), set()), ("check", "test", "ci")
    for name in _MAKEFILES:
        if (root / name).is_file():
            targets = {t for line in _read(root / name).splitlines() if (m := _TARGET.match(line)) for t in m.group(1).split()}
            return ("make",), name, targets, ("test", "check")
    return (), "", set(), ()


def _ci_commands(root: Path) -> tuple[str, ...]:
    found: list[str] = []
    workflows = root / ".github" / "workflows"
    for file in sorted(workflows.glob("*.y*ml")) if workflows.is_dir() else ():
        lines = _read(file).splitlines()
        for at, line in enumerate(lines):
            run = _RUN.match(line)
            if not run:
                continue
            body = [run.group(2)] if run.group(2) not in {"|", ">", "|-", ">-", "|+"} else []
            if not body:
                indent = len(run.group(1))
                for later in lines[at + 1 :]:
                    if later.strip() and len(later) - len(later.lstrip()) <= indent:
                        break
                    body.append(later.strip())
            found += [text for text in body if text and not text.startswith("#") and _TESTISH.search(text)]
    return tuple(dict.fromkeys(found))[:_CI_LINES]


def _nested(root: Path) -> tuple[str, ...]:
    return tuple(sorted({p.parent.name for marker in _MARKERS for p in root.glob(f"*/{marker}")}))[:8]


def _missing(commands: tuple[Command, ...], root: Path, which: Callable[[str], str | None]) -> tuple[str, ...]:
    out: list[str] = []
    for command in commands:
        tool = command.argv[0]
        if "/" in tool and not tool.startswith("./"):
            continue  # a path inside the checkout that the install step makes (.venv/bin/python, vendor/bin/phpunit)
        present = (root / tool).is_file() if "/" in tool else which(tool) is not None
        if not present:
            out.append(tool)
    return tuple(dict.fromkeys(out))


def detect(root: Path, *, which: Callable[[str], str | None] = shutil.which) -> Detection:
    """Detect ``root``'s kinds and its install, build and test commands; ``missing_tools`` are programs not on this machine."""
    proposals = [p for rule in RULES if (p := rule(root)) is not None]
    first = proposals[0] if proposals else Proposal("")
    install, build, test = first.install, first.build, first.test
    others: list[tuple[str, Command]] = []
    for extra in proposals[1:]:
        others += [("install", c) for c in extra.install]
        others += [(phase, c) for phase, c in (("build", extra.build), ("test", extra.test)) if c is not None]
    prefix, file, recipes, test_names = _task_runner(root)
    notes = [note for p in proposals for note in p.notes]
    if prefix:
        for name in _INSTALL:
            if name in recipes:
                others += [("install", c) for c in install]
                install = (Command((*prefix, name), f"{file} recipe `{name}`"),)
                break
        if "build" in recipes:
            others += [("build", build)] if build else []
            build = Command((*prefix, "build"), f"{file} recipe `build`")
        for name in test_names:
            if name in recipes:
                others += [("test", test)] if test else []
                runner = test.runner if test else ""
                test = Command((*prefix, name), f"{file} recipe `{name}`", runner)
                narrower = [
                    ("test", Command((*prefix, n), f"{file} recipe `{n}`", runner)) for n in test_names if n != name and n in recipes
                ]
                others = narrower + others  # the repo's own narrower recipe is a better second choice than the usual command
                break
    if not proposals and not prefix:
        nested = _nested(root)
        if nested:
            notes.append(f"Nothing at the top level, but these folders look like projects: {', '.join(nested)}. Onboard one of them.")
    commands = tuple(c for c in (*install, build, test) if c is not None)
    return Detection(
        kinds=tuple(p.kind for p in proposals),
        install=install,
        build=build,
        test=test,
        others=tuple(others),
        missing_tools=_missing(commands, root, which),
        ci=_ci_commands(root),
        notes=tuple(notes),
        locked=all(p.locked for p in proposals),
    )


def override(
    found: Detection, root: Path, *, install: str = "", build: str = "", test: str = "", which: Callable[[str], str | None] = shutil.which
) -> Detection:
    """Replace detected commands with ones a person gave (shell-style strings); the detected ones become alternatives."""
    out, others = found, list(found.others)
    if install:
        others += [("install", c) for c in found.install]
        out = replace(out, install=(Command(tuple(shlex.split(install)), "given by hand"),))
    if build:
        others += [("build", found.build)] if found.build else []
        out = replace(out, build=Command(tuple(shlex.split(build)), "given by hand"))
    if test:
        others += [("test", found.test)] if found.test else []
        out = replace(out, test=Command(tuple(shlex.split(test)), "given by hand", found.test.runner if found.test else ""))
    commands = tuple(c for c in (*out.install, out.build, out.test) if c is not None)
    return replace(out, others=tuple(others), missing_tools=_missing(commands, root, which))
