from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from any_repo_detect import SOURCE_SUFFIXES, Command, Detection
from any_test_results import PROBE_DIR_ENV, PROBE_PLUGIN, PROBE_ROOT_ENV, collect

from yosefactory import repo_box
from yosefactory.onboard.model import Canary, Measurement, Options, Step, TestRun

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["Probe", "Run", "environment", "instrument", "measure", "pick_canaries", "run_tests"]

type Run = Callable[[tuple[str, ...], Path, Mapping[str, str], float, Path], tuple[int | None, float]]

_TAIL = 4000
_MIN_CANARY_BYTES = 200
_PROBE_PLACEHOLDER = "{probe}"
_GARBAGE = "<<<<<<< yose canary: this file was broken on purpose by `yose onboard`; restore it from git\n"
_KEEP = {
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "TMPDIR",
    "TMP",
    "TEMP",
    "SHELL",
    "TERM",
    "NO_PROXY",
    "no_proxy",
    "ALL_PROXY",
    "all_proxy",
    "GOPATH",
    "GOROOT",
    "GOPROXY",
    "GOFLAGS",
    "GOCACHE",
    "GOMODCACHE",
    "GONOSUMDB",
    "GOPRIVATE",
    "GOSUMDB",
    "GOTOOLCHAIN",
    "GOBIN",
    "_JAVA_OPTIONS",
    "RUSTFLAGS",
    "RUSTC_WRAPPER",
    "CC",
    "CXX",
    "LD_LIBRARY_PATH",
    "PKG_CONFIG_PATH",
    "BUN_INSTALL",
    "RBENV_ROOT",
    "NVM_DIR",
    "DOTNET_ROOT",
    "HEX_CACERTS_PATH",
    "DENO_CERT",
    "NIX_SSL_CERT_FILE",
    "AWS_CA_BUNDLE",
}
_KEEP_PREFIXES = (
    "LC_",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "http_proxy",
    "https_proxy",
    "SSL_",
    "REQUESTS_CA",
    "CURL_CA",
    "NODE_",
    "NPM_CONFIG_",
    "npm_config_",
    "YARN_",
    "UV_",
    "PIP_",
    "CARGO_",
    "RUSTUP_",
    "CGO_",
    "JAVA_",
    "MAVEN_",
    "GRADLE_",
    "MISE_",
    "XDG_",
    "GIT_SSL",
    "PYENV_",
    "ASDF_",
)
_KEEP_WHOLE = ("GIT_CONFIG_",)
_SECRET = re.compile(r"TOKEN|SECRET|PASS|CREDENTIAL|AUTH|_KEY|APIKEY|PRIVATE_|_PAT$", re.IGNORECASE)
_SECRET_VALUE = re.compile(r"authorization|://[^/@\s]+:[^/@\s]+@", re.IGNORECASE)
_NOT_SOURCE = re.compile(
    r"(^|/)(tests?|testing|specs?|__tests__|e2e|docs?|examples?|samples?|vendor|third_party|node_modules|migrations|fixtures|"
    r"benchmarks?|benches|scripts|tools|\.[^/]+)/"
    r"|(^|/)(test_[^/]*|[^/]*_tests?\.[a-z]+|[^/]*\.(test|spec)\.[a-z]+|conftest\.py|setup\.py|__init__\.py|__main__\.py|"
    r"noxfile\.py|build\.rs|[^/]*\.config\.[a-z]+|[^/]*\.d\.ts)$"
)
_NODE_EXTRA = {
    "jest": ("--json", "--outputFile={probe}/jest-1.json"),
    "vitest": ("--reporter=default", "--reporter=junit", "--outputFile.junit={probe}/vitest.xml"),
    "mocha": ("--reporter", "xunit", "--reporter-option", "output={probe}/mocha.xml"),
}


def run_process(argv: tuple[str, ...], cwd: Path, env: Mapping[str, str], timeout: float, log: Path) -> tuple[int | None, float]:
    started = time.monotonic()
    probe = Path(env[PROBE_DIR_ENV]) if PROBE_DIR_ENV in env else None
    plugins = tuple(Path(p) for p in env.get("PYTHONPATH", "").split(os.pathsep) if p)
    code, output = repo_box.run(
        argv, cwd, options=repo_box.LaunchOptions(env=env, timeout=timeout, writable=(probe,) if probe else (), readable=plugins)
    )
    log.write_text(output, encoding="utf-8")
    return code, time.monotonic() - started


def environment(ambient: Mapping[str, str], probe: Path, plugin: Path, work: Path) -> dict[str, str]:
    env = {
        k: v
        for k, v in ambient.items()
        if (k in _KEEP or k.startswith(_KEEP_WHOLE) or (k.startswith(_KEEP_PREFIXES) and not _SECRET.search(k)))
        and not _SECRET_VALUE.search(v)
    }
    env["CI"] = "true"
    env[PROBE_DIR_ENV], env[PROBE_ROOT_ENV] = str(probe), str(work)
    env["PYTHONPATH"] = os.pathsep.join(part for part in (str(plugin), ambient.get("PYTHONPATH", "")) if part)
    env["PYTEST_ADDOPTS"] = "-p test_results_probe"
    return env


def instrument(command: Command, probe: Path) -> tuple[str, ...]:
    argv = command.argv
    if argv[:2] == ("go", "test") and "-json" not in argv:
        return ("go", "test", "-json", *argv[2:])
    if argv[0] in {"npm", "pnpm", "yarn", "bun"} and argv[1:] in {("test",), ("run", "test")} and command.runner in _NODE_EXTRA:
        extra = tuple(part.replace(_PROBE_PLACEHOLDER, str(probe)) for part in _NODE_EXTRA[command.runner])
        return (*argv, *extra) if argv[0] in {"pnpm", "yarn"} else (*argv, "--", *extra)
    return argv


def pick_canaries(files: tuple[str, ...], kinds: tuple[str, ...], count: int, work: Path) -> tuple[str, ...]:
    suffixes = tuple(s for kind in kinds for s in SOURCE_SUFFIXES.get(kind, ()))
    chosen: list[str] = []
    for name in sorted(files, key=lambda n: hashlib.sha256(n.encode()).hexdigest()):
        if len(chosen) >= count:
            break
        path = work / name
        usable = path.is_file() and not path.is_symlink() and path.stat().st_size >= _MIN_CANARY_BYTES
        if name.endswith(suffixes) and not _NOT_SOURCE.search(name) and usable:
            chosen.append(name)
    return tuple(chosen)


@dataclass(frozen=True, slots=True)
class Probe:
    work: Path
    out: Path
    options: Options
    ambient: Mapping[str, str]
    run: Run = run_process


class _Session:
    def __init__(self, work: Path, out: Path, options: Options, ambient: Mapping[str, str], run: Run) -> None:
        self.work, self.options, self.run = work, options, run
        self.logs, self.probe, plugin = out / "logs", out / "probe", out / "plugin"
        for folder in (self.logs, self.probe, plugin):
            folder.mkdir(parents=True, exist_ok=True)
        (plugin / "test_results_probe.py").write_text(PROBE_PLUGIN, encoding="utf-8")
        self.env = environment(ambient, self.probe, plugin, work)
        self.started = time.monotonic()
        self.wrap = tuple(part.replace("{dir}", str(work)) for part in options.wrap)

    def left(self) -> float:
        return self.options.budget_s - (time.monotonic() - self.started)

    def step(self, argv: tuple[str, ...], label: str) -> Step:
        log = self.logs / f"{label}.log"
        code, seconds = self.run((*self.wrap, *argv), self.work, self.env, self.options.timeout_s, log)
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        return Step(argv, code, seconds, str(log), text[-_TAIL:])

    def test(self, argv: tuple[str, ...], label: str) -> TestRun:
        since = time.time() - 1
        step = self.step(argv, label)
        text = (self.logs / f"{label}.log").read_text(encoding="utf-8", errors="replace") if (self.logs / f"{label}.log").is_file() else ""
        found = collect(self.work, self.probe, text, since)
        return TestRun(step, {k: v[0] for k, v in found.items()}, {k: v[1] for k, v in found.items()})


def run_tests(probe: Probe, argv: tuple[str, ...], *, label: str = "check") -> TestRun:
    session = _Session(probe.work, probe.out, probe.options, probe.ambient, probe.run)
    return session.test(tuple(part.replace(_PROBE_PLACEHOLDER, str(session.probe)) for part in argv), label)


def _baseline_runs(session: _Session, command: Command, notes: list[str]) -> list[TestRun]:
    argv = instrument(command, session.probe)
    first = session.test(argv, "test-1")
    if argv != command.argv and not first.tests:
        plain = session.test(command.argv, "test-1-plain")
        if plain.step.ok or not first.step.ok:
            notes.append("Asking the test tool for a per-test report gave nothing, so the plain command was measured instead.")
            argv, first = command.argv, plain
    runs = [first]
    while len(runs) < session.options.runs and first.step.exit_code is not None:
        if session.left() < first.step.seconds:
            notes.append(f"Time budget: the tests ran {len(runs)} time(s), not {session.options.runs}.")
            break
        runs.append(session.test(argv, f"test-{len(runs) + 1}"))
    return runs


def _canaries(session: _Session, argv: tuple[str, ...], runs: list[TestRun], names: tuple[str, ...], notes: list[str]) -> list[Canary]:
    green = all(r.step.ok for r in runs)
    if not green and not any(r.tests for r in runs):
        notes.append("Canaries skipped: the check is already red and names no tests, so a new failure cannot be told from an old one.")
        return []
    known = frozenset().union(*(r.failed for r in runs))
    steady = frozenset(name for name in runs[0].tests if all(r.tests.get(name) == "passed" for r in runs))
    slowest = max(r.step.seconds for r in runs)
    out: list[Canary] = []
    for at, name in enumerate(names, 1):
        if session.left() < slowest:
            notes.append(f"Time budget: {len(out)} of {len(names)} canaries were tried.")
            break
        path = session.work / name
        saved = path.read_bytes()
        try:
            path.write_text(_GARBAGE, encoding="utf-8")
            trial = session.test(argv, f"canary-{at}")
        finally:
            path.write_bytes(saved)
        new, seen = trial.failed - known, len(trial.tests)
        if trial.step.exit_code is None:
            out.append(Canary(name, None, "the run timed out", seen))
        elif new:
            out.append(Canary(name, noticed=True, how=f"{len(new)} more test(s) failed", tests=seen))
        elif not trial.step.ok and (lost := sum(1 for name in steady if trial.tests.get(name) != "passed")):
            out.append(Canary(name, noticed=True, how=f"{lost} test(s) that always passed no longer did", tests=seen))
        elif green and not trial.step.ok:
            out.append(Canary(name, noticed=True, how=f"the check went red (exit {trial.step.exit_code})", tests=seen))
        else:
            out.append(Canary(name, noticed=False, how="the check gave the same result as before", tests=seen))
    return out


def measure(
    probe: Probe,
    found: Detection,
    *,
    files: tuple[str, ...] = (),
) -> Measurement:
    session = _Session(probe.work, probe.out, probe.options, probe.ambient, probe.run)
    notes: list[str] = []
    install: list[Step] = []
    for at, command in enumerate(found.install, 1):
        install.append(session.step(command.argv, f"install-{at}"))
        if not install[-1].ok:
            return Measurement(tuple(install), notes=tuple(notes))
    build = session.step(found.build.argv, "build") if found.build else None
    if found.test is None or (build is not None and not build.ok):
        return Measurement(tuple(install), build, notes=tuple(notes))
    runs = _baseline_runs(session, found.test, notes)
    argv = runs[-1].step.argv
    canaries: list[Canary] = []
    if probe.options.canaries > 0 and runs[0].step.exit_code is not None:
        names = pick_canaries(files, found.kinds, probe.options.canaries, probe.work)
        if not names:
            notes.append("Canaries skipped: no source files were recognised to break.")
        canaries = _canaries(session, argv, runs, names, notes)
    return Measurement(tuple(install), build, tuple(runs), tuple(canaries), tuple(notes))
