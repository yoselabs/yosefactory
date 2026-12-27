"""A workflow node whose command is ``yose-unity <verb>``: a Unity check in the slot, set up by ``[unity]`` in ``yose.toml``.

    [unity]
    project = "client"      # the Unity project folder inside the repository
    target = "osxuniversal" # -buildTarget; leave out for the project's own
    editors = 2             # Editors running at once on this machine, across every slot and repository
    probe = "slot"          # "slot": the factory copies its probe file into the slot and keeps it out of commits; "off": none

Verbs: ``prepare``, ``compile``, ``test <EditMode|PlayMode> [filter]``, ``preflight``. Every verb but ``preflight`` first brings
the slot's Library to ready (seeding it from the main checkout's when that one is warm), so a workflow needs no separate step.
The table is read from a git ref, never from the slot's files: a run cannot point its own checks somewhere else.
"""

from __future__ import annotations

import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from any_lease import Leases, LeaseTimeoutError, OwnLimit

from yosefactory.place import env_for
from yosefactory.unity import repo, slot
from yosefactory.unity.editor import EDITOR_ENV, PROBE, Editor, Outcome, Project, UnityError, editor_for, find_project, render

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["COMMAND", "EXCLUDES", "REF", "Settings", "load", "node", "parse"]

COMMAND = "yose-unity"
FILE = "yose.toml"
REF = "origin/main"
SEAT = "unity-editor"
# What the factory itself leaves in a Unity project folder; none of it may show up as a change or block a slot.
EXCLUDES = (
    "**/Assets/YoseFactoryProbe/",
    "**/Assets/YoseFactoryProbe.meta",
    "**/Logs/yose/",
    "**/Library.seeding/",
    "**/Library.broken-*/",
)
_SOURCE = Path(__file__).parent / "YoseProbe.cs"
_DEFAULT_TIMEOUT = 3600.0


@dataclass(frozen=True, slots=True)
class Settings:
    project: str
    target: str = ""
    editors: int = 2
    probe: str = "slot"


def parse(text: str) -> Settings | None:
    """The ``[unity]`` table of a ``yose.toml``; None when the file has none (the project is not a Unity project)."""
    try:
        table = tomllib.loads(text).get("unity")
    except tomllib.TOMLDecodeError as exc:
        message = f"{FILE} is not TOML ({exc})"
        raise UnityError(message) from exc
    if table is None:
        return None
    project, target = table.get("project", "."), table.get("target", "")
    editors, probe = table.get("editors", 2), table.get("probe", "slot")
    folder = Path(project) if isinstance(project, str) else None
    if folder is None or folder.is_absolute() or ".." in folder.parts or not isinstance(target, str):
        message = f"{FILE}: [unity] project must be a folder inside the repository and target a string"
        raise UnityError(message)
    if not isinstance(editors, int) or editors < 1 or probe not in {"slot", "off"}:
        message = f'{FILE}: [unity] editors must be 1 or more and probe "slot" or "off"'
        raise UnityError(message)
    return Settings(project, target, editors, probe)


def load(checkout: Path, ref: str = REF) -> Settings | None:
    """The Unity settings the repository of ``checkout`` has at git ``ref``; a ref that does not resolve is an error, not a default."""
    found = subprocess.run(("git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"), cwd=checkout, check=False, capture_output=True)
    if found.returncode != 0:
        message = f"cannot read {FILE}: {ref!r} is not a commit in {checkout}"
        raise UnityError(message)
    shown = subprocess.run(("git", "show", f"{ref}:{FILE}"), cwd=checkout, check=False, capture_output=True, text=True)
    return parse(shown.stdout) if shown.returncode == 0 else None


def node(
    argv: tuple[str, ...], checkout: Path, *, timeout: float | None, ambient: Mapping[str, str], ref: str = REF, seats: Path | None = None
) -> tuple[bool, str]:
    """Run ``yose-unity <verb> ...`` for the Unity project of ``checkout``; returns ok and the few lines worth showing.

    Not ok covers two cases the text tells apart: ``fail`` (the change is wrong) and ``error`` (licence, a second Editor, a
    timeout, no seat, a refusal), which says nothing about the change. ``seats`` is where the machine's Editor seats are counted.
    """
    verb = argv[1] if len(argv) > 1 else ""
    limit = timeout or _DEFAULT_TIMEOUT
    try:
        return _node(argv, verb, checkout, limit=limit, ambient=ambient, ref=ref, seats=seats)
    except LeaseTimeoutError:
        return False, f"unity {verb}: error (no-seat): every Editor seat on this machine stayed taken for {limit:.0f}s"
    except UnityError as exc:
        return False, f"unity {verb}: error (refused): {exc}"


def _node(
    argv: tuple[str, ...], verb: str, checkout: Path, *, limit: float, ambient: Mapping[str, str], ref: str, seats: Path | None
) -> tuple[bool, str]:
    settings = load(checkout, ref)
    if settings is None:
        message = f"{FILE} on {ref} has no [unity] table"
        raise UnityError(message)
    project = find_project(checkout / settings.project)
    if verb == "preflight":
        problems = repo.preflight(project)
        return not problems, "\n".join(problems) if problems else "unity preflight: pass"
    if verb not in {"prepare", "compile", "test"}:
        message = f"unknown verb {verb!r}; use prepare, compile, test <EditMode|PlayMode> or preflight"
        raise UnityError(message)
    env = {**env_for("check", ambient), **{k: v for k, v in ambient.items() if k == EDITOR_ENV}}
    editor = Editor(project, editor_for(project, ambient), env, slot.state_dir(project), settings.target)
    _keep_out_of_commits(checkout)
    if settings.probe == "slot":
        _install_probe(project)
    root = seats if seats is not None else Path(ambient.get("HOME") or Path.home()) / ".cache" / "yose" / "leases"
    with Leases(root).acquire(SEAT, OwnLimit(settings.editors), timeout=limit, label=str(checkout)):
        return _check(editor, argv, limit, _seed_source(checkout, settings))


def _check(editor: Editor, argv: tuple[str, ...], limit: float, seed_from: Path | None) -> tuple[bool, str]:
    project, where = editor.project, editor.out
    try:
        prepared = slot.prepare(editor, where, limit, seed_from=seed_from)
    except UnityError as exc:
        if seed_from is None or "copied" not in str(exc):
            raise
        prepared = slot.prepare(editor, where, limit)  # the warm Library is in use: import from nothing, slower and as good
    if not prepared.ready or argv[1] == "prepare":
        warm = prepared.outcome
        return prepared.ready, render(warm) if warm is not None else "unity prepare: pass (already ready)"
    outcome: Outcome
    if argv[1] == "compile":
        if prepared.outcome is not None:
            return True, render(prepared.outcome)  # the warm launch just compiled this very tree
        outcome = slot.guarded(project, where, "compile", lambda: editor.compile(limit))
    else:
        platform = argv[2] if len(argv) > 2 else "EditMode"
        only = argv[3] if len(argv) > 3 else ""
        outcome = slot.guarded(project, where, "test", lambda: editor.tests(platform, limit, only=only))
    return outcome.ok, render(outcome)


def _common_dir(checkout: Path) -> Path | None:
    done = subprocess.run(
        ("git", "rev-parse", "--path-format=absolute", "--git-common-dir"), cwd=checkout, check=False, capture_output=True, text=True
    )
    return Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None


def _keep_out_of_commits(checkout: Path) -> None:
    """Add ``EXCLUDES`` to the clone's ``info/exclude`` (shared by every worktree), once."""
    common = _common_dir(checkout)
    if common is None:
        return
    file = common / "info" / "exclude"
    have = file.read_text(encoding="utf-8").splitlines() if file.is_file() else []
    missing = [line for line in EXCLUDES if line not in have]
    if missing:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("\n".join([*have, *missing]) + "\n", encoding="utf-8")


def _install_probe(project: Project) -> None:
    target = project.root / PROBE
    if not target.is_file() or target.read_bytes() != _SOURCE.read_bytes():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_SOURCE, target)


def _seed_source(checkout: Path, settings: Settings) -> Path | None:
    """The main checkout's Library for the same project, when this checkout is a worktree of it and that Library exists."""
    common = _common_dir(checkout)
    if common is None or common.parent.resolve() == checkout.resolve():
        return None
    library = common.parent / settings.project / "Library"
    return library if library.is_dir() else None
