"""Per-language rules: which files mark a kind of project, and its usual install, build and test commands."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from yosefactory.onboard.model import Command

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["RULES", "SOURCE_SUFFIXES", "Proposal"]

SOURCE_SUFFIXES: dict[str, tuple[str, ...]] = {
    "python": (".py",),
    "node": (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"),
    "rust": (".rs",),
    "go": (".go",),
    "java": (".java", ".kt", ".scala"),
    "ruby": (".rb",),
    "php": (".php",),
    "dotnet": (".cs", ".fs"),
    "elixir": (".ex",),
    "unity": (".cs",),
}
_TEST_EXTRAS = ("test", "tests", "testing", "dev", "develop", "development")
_NODE_RUNNERS = ("vitest", "jest", "mocha")


@dataclass(frozen=True, slots=True)
class Proposal:
    kind: str
    install: tuple[Command, ...] = ()
    build: Command | None = None
    test: Command | None = None
    notes: tuple[str, ...] = ()
    locked: bool = True


def _table(value: object) -> dict[str, object]:
    return {str(k): v for k, v in value.items()} if isinstance(value, dict) else {}


def _toml(path: Path) -> dict[str, object]:
    try:
        return _table(tomllib.loads(path.read_text(encoding="utf-8", errors="replace")))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _python(root: Path) -> Proposal | None:
    pyproject = root / "pyproject.toml"
    requirements = sorted(p.name for p in root.glob("requirements*.txt"))
    if not (pyproject.is_file() or (root / "setup.py").is_file() or (root / "setup.cfg").is_file() or requirements):
        return None
    for lock, tool in (("uv.lock", "uv"), ("poetry.lock", "poetry"), ("pdm.lock", "pdm")):
        if (root / lock).is_file():
            sync = "sync" if tool == "uv" else "install"
            test = Command((tool, "run", "pytest"), f"{lock}: a {tool} project; pytest is the usual runner", "pytest")
            return Proposal("python", (Command((tool, sync), lock),), None, test)
    data = _toml(pyproject)
    project = _table(data.get("project"))
    extras = [name for name in _table(project.get("optional-dependencies")) if name.lower() in _TEST_EXTRAS]
    groups = [name for name in _table(data.get("dependency-groups")) if name.lower() in _TEST_EXTRAS]
    pip: list[str] = ["uv", "pip", "install", "--python", ".venv", "pytest"]
    if pyproject.is_file() or (root / "setup.py").is_file() or (root / "setup.cfg").is_file():
        pip += ["-e", f".[{','.join(extras)}]" if extras else "."]
        for group in groups:
            pip += ["--group", group]
    wanted = [r for r in requirements if r != "requirements.txt"] if (pyproject.is_file() and requirements) else requirements
    for name in wanted:
        pip += ["-r", name]
    source = "pyproject.toml" if pyproject.is_file() else "setup.py" if (root / "setup.py").is_file() else requirements[0]
    install = (Command(("uv", "venv", ".venv"), f"{source}: no lock file, so a fresh virtualenv"), Command(tuple(pip), source))
    test = Command((".venv/bin/python", "-m", "pytest"), f"{source}: pytest is the usual runner", "pytest")
    note = "No lock file: two installs can differ, so a failure may come from a dependency that moved."
    return Proposal("python", install, None, test, (note,), locked=False)


def _node_manager(root: Path, package: dict[str, object]) -> tuple[str, tuple[str, ...], bool]:
    for lock, tool, argv in (
        ("pnpm-lock.yaml", "pnpm", ("pnpm", "install", "--frozen-lockfile")),
        ("yarn.lock", "yarn", ("yarn", "install", "--frozen-lockfile")),
        ("bun.lockb", "bun", ("bun", "install", "--frozen-lockfile")),
        ("bun.lock", "bun", ("bun", "install", "--frozen-lockfile")),
        ("package-lock.json", "npm", ("npm", "ci")),
        ("npm-shrinkwrap.json", "npm", ("npm", "ci")),
    ):
        if (root / lock).is_file():
            return tool, argv, True
    declared = str(package.get("packageManager", "")).split("@")[0]
    tool = declared if declared in {"pnpm", "yarn", "bun"} else "npm"
    return tool, (tool, "install"), False


def _node(root: Path) -> Proposal | None:
    file = root / "package.json"
    if not file.is_file():
        return None
    try:
        package = _table(json.loads(file.read_text(encoding="utf-8", errors="replace")))
    except ValueError:
        package: dict[str, object] = {}
    scripts = {name: str(text) for name, text in _table(package.get("scripts")).items()}
    tool, install_argv, locked = _node_manager(root, package)
    build = Command((tool, "run", "build"), "package.json scripts.build") if "build" in scripts else None
    test = None
    script = scripts.get("test", "")
    if script and "no test specified" not in script:
        last = script.split("&&")[-1].split()
        runner = next((name for name in _NODE_RUNNERS if last and last[0] == name), "")
        argv = (tool, "run", "test") if tool == "bun" else (tool, "test")  # `bun test` is bun's own runner, not the script
        test = Command(argv, f"package.json scripts.test ({script})", runner)
    notes = () if locked else ("No lock file: two installs can differ, so a failure may come from a dependency that moved.",)
    return Proposal("node", (Command(install_argv, "package.json"),), build, test, notes, locked)


def _rust(root: Path) -> Proposal | None:
    if not (root / "Cargo.toml").is_file():
        return None
    locked = (root / "Cargo.lock").is_file()
    return Proposal(
        "rust",
        (Command(("cargo", "fetch"), "Cargo.toml"),),
        Command(("cargo", "build", "--all-targets"), "Cargo.toml"),
        Command(("cargo", "test", "--workspace"), "Cargo.toml", "cargo"),
        () if locked else ("No Cargo.lock: dependency versions are resolved fresh on each install.",),
        locked,
    )


def _go(root: Path) -> Proposal | None:
    if not (root / "go.mod").is_file():
        return None
    return Proposal(
        "go",
        (Command(("go", "mod", "download"), "go.mod"),),
        Command(("go", "build", "./..."), "go.mod"),
        Command(("go", "test", "./..."), "go.mod", "go"),
    )


def _java(root: Path) -> Proposal | None:
    if (root / "pom.xml").is_file():
        mvn = "./mvnw" if (root / "mvnw").is_file() else "mvn"
        build = Command((mvn, "-B", "-q", "-DskipTests", "package"), "pom.xml")
        return Proposal("java", (), build, Command((mvn, "-B", "test"), "pom.xml", "junit"))
    for name in ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"):
        if (root / name).is_file():
            gradle = "./gradlew" if (root / "gradlew").is_file() else "gradle"
            build = Command((gradle, "assemble", "--console=plain"), name)
            return Proposal("java", (), build, Command((gradle, "test", "--console=plain"), name, "junit"))
    return None


def _ruby(root: Path) -> Proposal | None:
    if not (root / "Gemfile").is_file():
        return None
    test = None
    if (root / "Rakefile").is_file():
        test = Command(("bundle", "exec", "rake"), "Rakefile: the default rake task")
    elif (root / "spec").is_dir():
        test = Command(("bundle", "exec", "rspec"), "spec/ directory")
    locked = (root / "Gemfile.lock").is_file()
    return Proposal("ruby", (Command(("bundle", "install"), "Gemfile"),), None, test, (), locked)


def _php(root: Path) -> Proposal | None:
    if not (root / "composer.json").is_file():
        return None
    test = None
    if (root / "phpunit.xml").is_file() or (root / "phpunit.xml.dist").is_file():
        test = Command(("vendor/bin/phpunit",), "phpunit.xml", "junit")
    install = (Command(("composer", "install", "--no-interaction"), "composer.json"),)
    return Proposal("php", install, None, test, (), (root / "composer.lock").is_file())


def _dotnet(root: Path) -> Proposal | None:
    marker = next((p.name for pattern in ("*.sln", "*.csproj", "*.fsproj") for p in root.glob(pattern)), "")
    if not marker or (root / "ProjectSettings" / "ProjectVersion.txt").is_file():
        return None
    return Proposal(
        "dotnet",
        (Command(("dotnet", "restore"), marker),),
        Command(("dotnet", "build", "--no-restore"), marker),
        Command(("dotnet", "test", "--no-build"), marker),
    )


def _elixir(root: Path) -> Proposal | None:
    if not (root / "mix.exs").is_file():
        return None
    return Proposal("elixir", (Command(("mix", "deps.get"), "mix.exs"),), None, Command(("mix", "test"), "mix.exs"))


def _unity(root: Path) -> Proposal | None:
    if not (root / "ProjectSettings" / "ProjectVersion.txt").is_file():
        return None
    note = (
        "A Unity project: importing it is expensive, so it wants prepared slots that are reused, on the machine that has the "
        "editor. Onboarding does not guess the editor's test command; set it by hand."
    )
    return Proposal("unity", notes=(note,))


RULES: tuple[Callable[[Path], Proposal | None], ...] = (_unity, _python, _node, _rust, _go, _java, _ruby, _php, _dotnet, _elixir)
