from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from any_sandbox import Box, UnenforceableError, check

from yosefactory.git_env import for_repo

if TYPE_CHECKING:
    from collections.abc import Mapping

    from yosefactory.place import Place


_LOGIN = (".credentials.json", "auth.json")
_SETTINGS = (
    "settings.json",
    "settings.local.json",
    "config.toml",
    "opencode.json",
    "models.json",
    "hooks",
    "plugins",
    "skills",
    "commands",
    "agents",
    "CLAUDE.md",
    "AGENTS.md",
)


_TOOL_PARENT_NAMES = ("node_modules", "versions")


def policy(slot: Path, place: Place, kind: str, exe: str, env: Mapping[str, str]) -> Box:

    if why := check():
        raise UnenforceableError(why)
    home = Path(env.get("HOME", str(Path.home()))).resolve()
    slot = slot.resolve()
    hidden = hidden_paths(home, place, env)
    reopened = [slot]
    frozen: list[Path] = []
    git = git_common(slot, env)
    if git is not None and not git.is_relative_to(slot):
        reopened.append(git)
        frozen.append(git)
    for entry, readonly in _login(kind, home, env, place):
        reopened.append(entry)
        if readonly:
            frozen.append(entry)
    reopened.extend(_sessions(kind, slot, home, env))

    frozen.extend(p for p in slot.parents if p.name == ".yose")
    tools = installed_tools(home, exe, env)
    reopened.extend(tools)
    frozen.extend(tools)
    denied = tuple(resolve_path(p, home) for p in place.deny)
    if key := _overrides(env).get("YOSE_LAND_SSH_KEY"):
        denied += (Path(key).resolve(),)
    if any(p.is_relative_to(root) or root.is_relative_to(p) for p in denied for root in reopened):
        message = "a required launch path overlaps a denied path; cannot reopen it safely"
        raise UnenforceableError(message)
    return Box(
        writable=(slot,),
        hidden=tuple(hidden),
        reopened=tuple(dict.fromkeys(reopened)),
        frozen=tuple(dict.fromkeys(frozen)),
        network="on",
        temp=True,
    )


def git_common(slot: Path, env: Mapping[str, str]) -> Path | None:

    if (git := shutil.which("git", path=env.get("PATH", ""))) is None:
        return None
    found = subprocess.run(
        (git, "rev-parse", "--path-format=absolute", "--git-common-dir"),
        cwd=slot,
        env={**for_repo(env), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    return Path(found.stdout.strip()).resolve() if found.returncode == 0 else None


def _login(kind: str, home: Path, env: Mapping[str, str], place: Place) -> list[tuple[Path, bool]]:

    wanted = [(config / name, name in _SETTINGS) for config in _configs(kind, home, env) for name in (*_LOGIN, *_SETTINGS)]
    if kind == "claude":
        wanted.append((home / ".claude.json", True))
    denied = tuple(resolve_path(p, home) for p in place.deny)
    return [
        (entry.resolve(), readonly)
        for entry, readonly in wanted
        if entry.exists() and not entry.is_symlink() and not any(entry.is_relative_to(p) or p.is_relative_to(entry) for p in denied)
    ]


def _sessions(kind: str, slot: Path, home: Path, env: Mapping[str, str]) -> tuple[Path, ...]:

    if kind == "claude":
        folder = _configs(kind, home, env)[0] / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(slot))
    elif kind == "codex":
        folder = _codex_state(home)
        _link_codex(folder, _configs(kind, home, env)[0])
    else:
        return ()
    folder.mkdir(parents=True, exist_ok=True)
    return (folder.resolve(),)


def _codex_state(home: Path) -> Path:

    return home / ".local/state/yose/codex"


def _link_codex(folder: Path, owner: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in (*_LOGIN, *_SETTINGS):
        link = folder / name

        if link.is_symlink() or link.is_file():
            link.unlink()
        elif link.is_dir():
            shutil.rmtree(link)
        if (owner / name).exists():
            link.symlink_to(owner / name)


def own_home(kind: str, env: Mapping[str, str]) -> dict[str, str]:

    if kind != "codex":
        return dict(env)
    return {**env, "CODEX_HOME": str(_codex_state(Path(env.get("HOME", str(Path.home()))).resolve()))}


def installed_tools(home: Path, exe: str, env: Mapping[str, str]) -> tuple[Path, ...]:
    tools = [Path("/opt/orbstack-guest/etc")] + [
        home / p
        for p in (
            ".local/share/mise/installs",
            ".local/share/mise/shims",
            ".local/share/uv/python",
            ".local/share/pnpm",
            ".nix-profile",
            ".local/state/nix/profiles/profile",
        )
    ]
    for name in (exe, "uv", "just", "mise", "node", "python", "python3"):
        if found := shutil.which(name, path=env.get("PATH", "")):
            tool = Path(found).resolve()
            tools.append(tool)

            for parent in tool.parents:
                if parent.name in _TOOL_PARENT_NAMES:
                    tools.append(parent)
                    break

    for entry in env.get("PATH", "").split(os.pathsep):
        folder = Path(entry).resolve() if entry else None
        if folder is not None and folder.is_dir() and folder != home and folder.is_relative_to(home):
            tools.append(folder.parent if (folder.parent / "pyvenv.cfg").is_file() else folder)
    return tuple(dict.fromkeys(p.resolve() for p in tools if p.exists()))


def seal(argv: list[str], box: Box) -> list[str]:

    if sys.platform != "linux":
        return argv
    pins = [str(git) for folder in box.writable if (git := folder / ".git").exists()]
    at = argv.index("--")
    return [*argv[:at], *(word for git in pins for word in ("--ro-bind", git, git)), *argv[at:]]


def environment(box: Box, kind: str, env: Mapping[str, str]) -> dict[str, str]:

    bins = [str(p.parent) for p in box.frozen if p.is_file() and os.access(p, os.X_OK)]
    bins += [str(p / "bin") for p in box.frozen if (p / "bin").is_dir()]
    return {**(dict(env) if kind == "step" else own_home(kind, env)), "PATH": os.pathsep.join((*dict.fromkeys(bins), env.get("PATH", "")))}


def resolve_path(value: str, home: Path) -> Path:
    return (home / value[2:] if value.startswith("~/") else Path(value)).resolve()


def _configs(kind: str, home: Path, env: Mapping[str, str]) -> tuple[Path, ...]:
    match kind:
        case "claude":
            return (Path(env.get("CLAUDE_CONFIG_DIR", str(home / ".claude"))),)
        case "codex":
            return (Path(env.get("CODEX_HOME", str(home / ".codex"))),)
        case "opencode":
            return tuple(
                Path(env.get(var, str(home / default))) / "opencode"
                for var, default in (("XDG_CONFIG_HOME", ".config"), ("XDG_DATA_HOME", ".local/share"), ("XDG_STATE_HOME", ".local/state"))
            )
        case "pi":
            return (Path(env.get("PI_CODING_AGENT_DIR", str(home / ".pi/agent"))),)
        case _:
            message = f"no box policy for {kind!r}"
            raise ValueError(message)


def _overrides(env: Mapping[str, str]) -> dict[str, str]:
    names = (
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "PI_CODING_AGENT_DIR",
        "PI_CODING_AGENT_SESSION_DIR",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "SSH_AUTH_SOCK",
        "YOSE_LAND_SSH_KEY",
    )
    return {**{name: os.environ[name] for name in names if name in os.environ}, **env}


def private_paths(home: Path, env: Mapping[str, str]) -> tuple[Path, ...]:

    env = _overrides(env)
    roots = [folder for kind in ("claude", "codex", "opencode", "pi") for folder in _configs(kind, home, env)]
    roots.append(_codex_state(home))
    private = [folder / name for folder in roots for name in (*_LOGIN, "projects", "sessions", "history.jsonl")]
    private.append(home / ".claude.json")
    if sessions := env.get("PI_CODING_AGENT_SESSION_DIR"):
        private.append(Path(sessions))
    if key := env.get("YOSE_LAND_SSH_KEY"):
        private.append(Path(key))
    return tuple(path.resolve() for path in private)


def hidden_paths(home: Path, place: Place, env: Mapping[str, str]) -> list[Path]:
    env = _overrides(env)
    hidden = [Path(env["YOSE_LAND_SSH_KEY"]).resolve()] if env.get("YOSE_LAND_SSH_KEY") else []
    hidden += [home, *(resolve_path(p, home) for p in place.denied)]
    if sys.platform == "linux":
        hidden += [
            Path(p)
            for p in ("/run/docker.sock", "/var/run/docker.sock", f"/run/user/{os.getuid()}", "/mnt/mac", "/Users", "/opt/orbstack-guest")
        ]
    for harness in ("claude", "codex", "opencode", "pi"):
        hidden.extend(folder.resolve() for folder in _configs(harness, home, env))
    if socket := env.get("SSH_AUTH_SOCK"):
        hidden.append(Path(socket).resolve())
    if sessions := env.get("PI_CODING_AGENT_SESSION_DIR"):
        hidden.append(Path(sessions).resolve())
    return hidden
