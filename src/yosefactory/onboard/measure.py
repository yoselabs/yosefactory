"""Run the detected commands and record what happened: install, build, the tests several times, then canaries.

Repeating the tests separates a test that always fails here (already broken) from one that changes its mind (flaky). A
canary is a source file replaced with text that cannot compile or import: a check that stays green with it does not look at
that file. The code is someone else's: it runs with a small environment that leaves out anything that looks like a secret,
and behind ``Options.wrap`` when a sandbox is given. A small environment is not a sandbox.
"""

from __future__ import annotations

import hashlib
import os
import re
import signal
import subprocess
import time
from typing import TYPE_CHECKING

from any_repo_detect import SOURCE_SUFFIXES, Command, Detection
from any_test_results import PROBE_DIR_ENV, PROBE_PLUGIN, PROBE_ROOT_ENV, collect

from yosefactory.onboard.model import Canary, Measurement, Options, Step, TestRun

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

__all__ = ["Run", "environment", "instrument", "measure", "pick_canaries", "run_tests"]

type Run = Callable[[tuple[str, ...], Path, Mapping[str, str], float, Path], tuple[int | None, float]]

_TAIL = 4000
_GARBAGE = "<<<<<<< yose canary: this file was broken on purpose by `yose onboard`; restore it from git\n"
_KEEP = {
    "PATH", "HOME", "USER", "LANG", "TMPDIR", "TMP", "TEMP", "SHELL", "TERM", "NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy",
    "GOPATH", "GOROOT", "GOPROXY", "GOFLAGS", "GOCACHE", "GOMODCACHE", "GONOSUMDB", "GOPRIVATE", "GOSUMDB", "GOTOOLCHAIN", "GOBIN",
    "_JAVA_OPTIONS", "RUSTFLAGS", "RUSTC_WRAPPER", "CC", "CXX", "LD_LIBRARY_PATH", "PKG_CONFIG_PATH", "BUN_INSTALL", "RBENV_ROOT",
    "NVM_DIR", "DOTNET_ROOT", "HEX_CACERTS_PATH", "DENO_CERT", "NIX_SSL_CERT_FILE", "AWS_CA_BUNDLE",
}  # fmt: skip
_KEEP_PREFIXES = (
    "LC_", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "SSL_", "REQUESTS_CA", "CURL_CA", "NODE_", "NPM_CONFIG_",
    "npm_config_", "YARN_", "UV_", "PIP_", "CARGO_", "RUSTUP_", "CGO_", "JAVA_", "MAVEN_", "GRADLE_", "MISE_", "XDG_", "GIT_SSL",
    "PYENV_", "ASDF_",
)  # fmt: skip
_KEEP_WHOLE = ("GIT_CONFIG_",)  # git's settings from the environment (a proxy's CA): GIT_CONFIG_KEY_0 is a key name, not a key
_SECRET = re.compile(r"TOKEN|SECRET|PASS|CREDENTIAL|AUTH|_KEY|APIKEY|PRIVATE_|_PAT$", re.IGNORECASE)
_SECRET_VALUE = re.compile(r"authorization|://[^/@\s]+:[^/@\s]+@", re.IGNORECASE)  # a header, or a URL with a password in it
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


def _run(argv: tuple[str, ...], cwd: Path, env: Mapping[str, str], timeout: float, log: Path) -> tuple[int | None, float]:
    started = time.monotonic()
    with log.open("wb") as sink:
        try:
            child = subprocess.Popen(
                argv, cwd=cwd, env=dict(env), stdin=subprocess.DEVNULL, stdout=sink, stderr=sink, start_new_session=True
            )
        except OSError as exc:
            sink.write(f"could not start {argv[0]}: {exc}\n".encode())
            return 127, time.monotonic() - started
        try:
            code: int | None = child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)  # the whole group: a test runner's children outlive it otherwise
            child.wait()
            code = None
    return code, time.monotonic() - started


def environment(ambient: Mapping[str, str], probe: Path, plugin: Path, work: Path) -> dict[str, str]:
    """The environment untrusted commands get: toolchain and proxy settings, nothing that looks like a secret, plus the probe."""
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
    """The test command with whatever makes it report each test; unchanged when the environment alone does that (pytest)."""
    argv = command.argv
    if argv[:2] == ("go", "test") and "-json" not in argv:
        return ("go", "test", "-json", *argv[2:])
    if argv[0] in {"npm", "pnpm", "yarn", "bun"} and argv[1:] in {("test",), ("run", "test")} and command.runner in _NODE_EXTRA:
        extra = tuple(part.replace("{probe}", str(probe)) for part in _NODE_EXTRA[command.runner])
        return (*argv, *extra) if argv[0] in {"pnpm", "yarn"} else (*argv, "--", *extra)
    return argv


def pick_canaries(files: tuple[str, ...], kinds: tuple[str, ...], count: int, work: Path) -> tuple[str, ...]:
    """Up to ``count`` source files to break, the same ones every time for the same repository (ordered by a hash of the path)."""
    suffixes = tuple(s for kind in kinds for s in SOURCE_SUFFIXES.get(kind, ()))
    chosen: list[str] = []
    for name in sorted(files, key=lambda n: hashlib.sha256(n.encode()).hexdigest()):
        if len(chosen) >= count:
            break
        path = work / name
        usable = path.is_file() and not path.is_symlink() and path.stat().st_size >= 200  # a link may point outside the checkout
        if name.endswith(suffixes) and not _NOT_SOURCE.search(name) and usable:
            chosen.append(name)
    return tuple(chosen)


class _Session:
    """One measurement's moving parts: where it runs, its environment, its clock and its budget."""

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


def run_tests(
    work: Path, argv: tuple[str, ...], out: Path, options: Options, *, ambient: Mapping[str, str], run: Run = _run, label: str = "check"
) -> TestRun:
    """Run a test command once, exactly as onboarding measured it, and read its tests: what a later check uses.

    ``{probe}`` in ``argv`` is this run's probe folder (the baseline keeps report paths that way).
    """
    session = _Session(work, out, options, ambient, run)
    return session.test(tuple(part.replace("{probe}", str(session.probe)) for part in argv), label)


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
    work: Path,
    found: Detection,
    out: Path,
    options: Options,
    *,
    ambient: Mapping[str, str],
    files: tuple[str, ...] = (),
    run: Run = _run,
) -> Measurement:
    """Install, build, run the tests ``options.runs`` times and try canaries, stopping at the first step that cannot work.

    ``files`` are the repository's tracked files (canaries are picked from them); logs go under ``out``/logs.
    """
    session = _Session(work, out, options, ambient, run)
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
    if options.canaries > 0 and runs[0].step.exit_code is not None:
        names = pick_canaries(files, found.kinds, options.canaries, work)
        if not names:
            notes.append("Canaries skipped: no source files were recognised to break.")
        canaries = _canaries(session, argv, runs, names, notes)
    return Measurement(tuple(install), build, tuple(runs), tuple(canaries), tuple(notes))
