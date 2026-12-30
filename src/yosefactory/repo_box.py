"""The factory's repository-code policy, shared by synchronous and diagnostic launches."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from any_sandbox import Box, UnenforceableError, wrap
from any_sandbox.bwrap import env_files

from yosefactory import box as agent_box
from yosefactory import proc
from yosefactory.git_env import for_repo
from yosefactory.git_view import normal_git
from yosefactory.place import Place, PlaceError, env_for, load

if sys.platform == "linux":
    import pwd

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

_PRIVATE_TEMP = "/tmp/yose-tmp"  # noqa: S108 - a private tmpfs created in the child namespace
_TEMP = "/tmp"  # noqa: S108 - the host directory is never bound writable
_CONTROLS = ("config", "config.worktree", "hooks", "info", "commondir", "gitdir", "packed-refs", "refs", "logs/refs", "objects/info")


def _lease_root() -> Path:
    """Match gate_runner.gate_lease.default_root before replacing XDG_CACHE_HOME."""
    if value := os.environ.get("GATE_LEASE_ROOT"):
        return Path(value)
    if value := os.environ.get("XDG_CACHE_HOME"):
        return Path(value) / "gate-leases"
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".cache/gate-leases"


def _environment(cwd: Path, source: Mapping[str, str]) -> dict[str, str]:
    env = {
        k: v
        for k, v in env_for("check", source).items()
        if not re.search(r"TOKEN|SECRET|PASSWORD|AUTH|CREDENTIAL", k, re.IGNORECASE)
        and not re.search(r"://[^/\s]*@|authorization", v, re.IGNORECASE)
    }
    for key in ("YOSE_RECEIPTS", "PYTHONPATH", "PYTEST_ADDOPTS", "TEST_RESULTS_PROBE_DIR", "TEST_RESULTS_PROBE_ROOT"):
        if key in source:
            env[key] = source[key]
    owner = Path(env.get("HOME", str(Path.home()))).resolve()
    cache, leases = owner / ".local/state/yose/cache", _lease_root().resolve()
    for folder in (cache, leases):
        folder.mkdir(parents=True, exist_ok=True)
    env.update(
        UV_CACHE_DIR=str(cache / "uv"),
        XDG_CACHE_HOME=str(cache),
        UV_LINK_MODE="copy",
        GATE_LEASE_ROOT=str(leases),
        MISE_TRUSTED_CONFIG_PATHS=str(cwd),
        TMPDIR=_PRIVATE_TEMP,
    )
    for field in ("name", "email"):
        identity = subprocess.run(("git", "config", f"user.{field}"), cwd=cwd, env=for_repo(), capture_output=True, text=True, check=False)
        for role in ("AUTHOR", "COMMITTER"):
            key = f"GIT_{role}_{field.upper()}"
            if value := os.environ.get(key, identity.stdout.strip() if identity.returncode == 0 else ""):
                env[key] = value
    return env


def _place(cwd: Path, env: Mapping[str, str]) -> Place:
    if agent_box.git_common(cwd, env) is None:
        return Place()
    found = subprocess.run(
        ("git", "rev-parse", "--verify", "--quiet", "origin/main"), cwd=cwd, env=for_repo(env), capture_output=True, check=False
    )
    try:
        return load(cwd, "origin/main" if found.returncode == 0 else "HEAD")
    except PlaceError as exc:
        raise UnenforceableError(str(exc)) from exc


def _refuse(reason: str) -> None:
    raise UnenforceableError(reason)


def _metadata(cwd: Path, env: Mapping[str, str]) -> tuple[list[Path], list[Path], list[Path], Path | None]:
    if (cwd / ".git").is_symlink():
        _refuse("checkout .git is a symlink")
    common = agent_box.git_common(cwd, env)
    if common is None:
        if any((root / ".git").exists() or (root / ".git").is_symlink() for root in (cwd, *cwd.parents)):
            _refuse("cannot locate git metadata safely")
        return [], [], [], None
    for relative in (
        "info",
        "info/exclude",
        "objects",
        "objects/info",
        "refs",
        "refs/heads",
        "refs/heads/yose",
        "logs",
        "logs/refs",
        "logs/refs/heads",
        "logs/refs/heads/yose",
    ):
        if (common / relative).is_symlink():
            _refuse("git metadata contains a symlink")
    found = subprocess.run(
        ("git", "rev-parse", "--absolute-git-dir"), cwd=cwd, env=for_repo(env), capture_output=True, text=True, check=True
    )
    gitdir = Path(found.stdout.strip()).resolve()
    info = common / "info"
    info.mkdir(exist_ok=True)
    (common / "objects/info").mkdir(exist_ok=True)
    exclude = info / "exclude"
    text = exclude.read_text() if exclude.exists() else ""
    if ".yose/" not in text.splitlines():
        exclude.write_text(text + "\n.yose/\n")
    namespaces = [common / "refs/heads/yose", common / "logs/refs/heads/yose"]
    for folder in namespaces:
        folder.mkdir(parents=True, exist_ok=True)
        # Git prunes empty ref/reflog directories even for an absent ref; mount sources must survive until launch.
        (folder / ".keep").mkdir(exist_ok=True)
    pins = _control_pins(common, gitdir)
    if (cwd / ".git").is_file():
        pins.append(cwd / ".git")
    return [common, gitdir], [gitdir, common / "objects", *namespaces], pins, common


def _control_pins(common: Path, gitdir: Path) -> list[Path]:
    pins = []
    for root in dict.fromkeys((common, gitdir)):
        for name in _CONTROLS:
            if name == "objects/info" and root != common:
                continue
            path = root / name
            if path.is_symlink():
                _refuse("git control path is a symlink")
            if path.exists() or root == gitdir:
                pins.append(path)
    return pins


def _policy(
    argv: tuple[str, ...],
    cwd: Path,
    *,
    env: Mapping[str, str],
    source: Mapping[str, str],
    place: Place,
    home: Path | None,
    writable: tuple[Path, ...],
    readable: tuple[Path, ...],
) -> tuple[Box, list[Path], Path | None, tuple[Path, ...]]:
    owner = Path(env.get("HOME", str(Path.home()))).resolve()
    tools = agent_box.installed_tools(owner, argv[0], env)
    private = agent_box.private_paths(owner, source)
    if any(secret.is_relative_to(tool) or tool.is_relative_to(secret) for tool in tools for secret in private):
        _refuse("an installed tool path overlaps a harness login or session folder")
    factory = Path(__file__).resolve().parents[2]
    trusted = (*tools, factory / "src", factory / ".venv")
    reads = [*trusted, *(p.resolve() for p in readable)]
    if home is not None:
        reads.extend((home.resolve(), (home.parent / "skills").resolve()))
    git_reads, git_writes, pins, common = _metadata(cwd, env)
    reads.extend(git_reads)
    writes = [cwd, Path(env["XDG_CACHE_HOME"]), Path(env["GATE_LEASE_ROOT"]), *git_writes, *(p.resolve() for p in writable)]
    if any(secret.is_relative_to(path) or path.is_relative_to(secret) for path in (*reads, *writes) for secret in private):
        _refuse("a required step path overlaps a harness login or session folder")
    for value in place.denied:
        path = agent_box.resolve_path(value, owner)
        if any(p.is_relative_to(path) or path.is_relative_to(p) for p in (*reads, *writes)):
            _refuse("a required step path overlaps a denied path")
    boundary = Box(
        writable=tuple(writes),
        hidden=tuple(agent_box.hidden_paths(owner, place, source)),
        reopened=tuple(p for p in (*reads, *writes) if p.exists()),
        frozen=tuple(p for p in reads if p.exists()) + tuple(p for p in cwd.parents if p.name == ".yose"),
        network="on",
        temp=False,
    )
    return boundary, pins, common, tuple(p for p in trusted if p.exists())


def _remove_placeholder(path: Path, made: tuple[int, bytes]) -> None:
    """Remove a placeholder only while it is still what this launch made: git on the host may have put a real file there."""
    inode, content = made
    with contextlib.suppress(OSError):  # gone, or a folder that now has something in it
        if path.lstat().st_ino != inode:
            return
        if path.is_dir():
            path.rmdir()
        elif path.read_bytes() == content:
            path.unlink()


@contextmanager
def _pins(paths: list[Path]) -> Generator[list[str]]:
    with tempfile.TemporaryDirectory(prefix="yose-box-") as scratch, ExitStack() as cleanup:
        tail: list[str] = []
        for number, path in enumerate(dict.fromkeys(paths)):
            source = path
            if not path.exists():
                source = Path(scratch) / str(number)
                if path.name in ("hooks", "info", "refs"):
                    source.mkdir()
                    path.mkdir(parents=True)
                else:
                    source.write_text(".\n" if path.name == "commondir" else "")
                    # bwrap otherwise creates empty host destinations: Git needs a valid commondir
                    # while its child runs, even when the original file was absent.
                    with path.open("x") as file:
                        file.write(source.read_text())
                cleanup.callback(_remove_placeholder, path, (path.lstat().st_ino, b"" if path.is_dir() else path.read_bytes()))
            tail.extend(("--ro-bind", str(source), str(path)))
        yield tail


def _coverage(common: Path | None, cache: Path) -> list[str]:
    """blueprint keeps unit coverage data in the shared git dir and trusts it on the next gate. A sandboxed gate gets a
    folder of the factory's own in that place, so repository code never writes what the owner's gate reads."""
    if common is None:
        return []
    shared = common / "gate-coverage"
    if shared.is_symlink():
        _refuse("the shared coverage folder is a symlink")
    own = cache / "gate-coverage" / hashlib.sha256(str(common).encode()).hexdigest()[:16]
    own.mkdir(parents=True, exist_ok=True)
    shared.mkdir(exist_ok=True)
    return ["--bind", str(own), str(shared)]


def _copy_present(source: str, target: str) -> None:
    """A live database drops temporary files while it is copied: one that is already gone is not part of the copy."""
    with contextlib.suppress(FileNotFoundError):
        shutil.copy2(source, target)


@contextmanager
def _tracker(cwd: Path, common: Path | None) -> Generator[list[str]]:
    """The repository's issue tracker as a copy thrown away afterwards: a gate may read it (``beads-lint``), and repository
    code may not write it, since the factory takes its tickets from it."""
    root = common.parent if common is not None and common.name == ".git" else cwd
    beads = root / ".beads"
    if beads.is_symlink() or not beads.is_dir():
        yield []
        return
    with tempfile.TemporaryDirectory(prefix="yose-tracker-") as scratch:
        copy = Path(scratch) / ".beads"
        shutil.copytree(beads, copy, symlinks=True, copy_function=_copy_present)
        yield ["--bind", str(copy), str(beads)]


@contextmanager
def command(
    argv: tuple[str, ...],
    cwd: Path,
    *,
    env: Mapping[str, str] | None = None,
    place: Place | None = None,
    home: Path | None = None,
    writable: tuple[Path, ...] = (),
    readable: tuple[Path, ...] = (),
) -> Generator[tuple[tuple[str, ...], dict[str, str]]]:
    """Prepare one enforced launch, retaining its metadata pins until the child and its descendants stop."""
    if why := agent_box.check():
        _refuse(why)
    if sys.platform != "linux":
        _refuse("repository steps require Linux git metadata pins")
    cwd = cwd.resolve()
    source = os.environ if env is None else env
    clean = _environment(cwd, source)
    boundary, pins, common, trusted = _policy(
        argv,
        cwd,
        env=clean,
        source=source,
        place=place if place is not None else _place(cwd, clean),
        home=home,
        writable=writable,
        readable=readable,
    )
    with _pins(pins) as control, normal_git(cwd, common) as view, _tracker(cwd, common) as tracker:
        tail: list[str] = [*view, *tracker, *_coverage(common, Path(clean["XDG_CACHE_HOME"]))]
        args = wrap(boundary, argv)
        at = args.index("--ro-bind") + 3
        args[at:at] = ["--tmpfs", _TEMP, "--tmpfs", _PRIVATE_TEMP]  # both die with the child
        state = cwd / ".yose"
        if any(
            (state / name).exists()
            for name in (
                "slots",
                "leases",
                "journal.sqlite",
                "fence.sqlite",
                "events",
                "loop",
                "cases",
                "tickets",
                "onboard",
                "intents.jsonl",
                "routes.toml",
                "usage.jsonl",
                "history.jsonl",
                "land.jsonl",
                "mlflow.db",
            )
        ):
            if state.is_symlink():
                _refuse("factory state directory is a symlink")
            tail.extend(("--ro-bind", str(state), str(state)))
            for path in writable:
                tail.extend(("--bind", str(path.resolve()), str(path.resolve())))
        for path in trusted:
            tail.extend(("--ro-bind", str(path), str(path)))
        tail.extend(control)
        if common is not None:
            for path in (common / "refs/heads/yose", common / "logs/refs/heads/yose"):
                tail.extend(("--bind", str(path), str(path)))
        # The final tool binds must not undo any-sandbox's dotenv masks.
        for path in env_files(p for p in trusted if p.is_dir()):
            real = path.resolve()
            tail.extend(("--tmpfs", str(real)) if real.is_dir() else ("--ro-bind", "/dev/null", str(real)))
        at = args.index("--")
        args[at:at] = tail
        yield tuple(args), agent_box.environment(boundary, "step", clean)


def run(
    argv: tuple[str, ...],
    cwd: Path,
    *,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
    slot: Path | None = None,
    place: Place | None = None,
    home: Path | None = None,
    writable: tuple[Path, ...] = (),
    readable: tuple[Path, ...] = (),
) -> tuple[int | None, str]:
    """Enforcement failure is a failed command with its reason, never an unboxed retry."""
    try:
        with command(argv, cwd, env=env, place=place, home=home, writable=writable, readable=readable) as (args, clean):
            code, output = proc.run(args, cwd, env=clean, timeout=timeout, slot=slot)
            if code not in (0, None) and output.startswith("bwrap:"):
                return 126, f"sandbox launch failed: {output}"
            return code, output
    except (UnenforceableError, OSError, subprocess.CalledProcessError) as exc:
        return 126, f"no repository command: {exc}"
