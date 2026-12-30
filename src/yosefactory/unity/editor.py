from __future__ import annotations

import json
import re
import secrets
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, Unpack

from yosefactory import repo_box

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

_BOX_DENIED = 126

__all__ = ["EDITOR_ENV", "ERROR", "FAIL", "PASS", "PROBE", "Editor", "Failure", "Outcome", "Project", "UnityError"]
__all__ += ["editor_for", "find_project", "launch", "render", "scan"]

EDITOR_ENV = "YOSE_UNITY"
HUB = Path("/Applications/Unity/Hub/Editor")
PROBE = Path("Assets") / "Editor" / "YoseFactory" / "YoseProbe.cs"
PASS, FAIL, ERROR = "pass", "fail", "error"

_MAX_XML = 64 * 1024 * 1024
_SHOWN = 20
_PNG = b"\x89PNG\r\n\x1a\n"

_MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("licence", re.compile(r"No valid Unity Editor license|No valid entitlement found|Acquiring license failed")),
    ("locked", re.compile(r"another Unity instance is running with this project open|Multiple Unity instances cannot open")),
    ("compile", re.compile(r"error CS\d+|Scripts have compiler errors")),
    ("abort", re.compile(r"Aborting batchmode due to")),
)
_COMPILE_LINE = re.compile(r"^.*\berror CS\d+.*$", re.MULTILINE)

type Launch = Callable[[tuple[str, ...], Mapping[str, str], float], int | None]


class _OutcomeDetails(TypedDict, total=False):
    total: int
    passed: int
    failed: int
    skipped: int
    errors: tuple[str, ...]
    failures: tuple[Failure, ...]
    evidence: str
    proof: str


class UnityError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Project:
    root: Path
    version: str


@dataclass(frozen=True, slots=True)
class Failure:
    name: str
    message: str


@dataclass(frozen=True, slots=True)
class Outcome:
    verb: str
    verdict: str
    kind: str
    seconds: float
    exit_code: int | None
    log: str
    errors: tuple[str, ...] = ()
    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    failures: tuple[Failure, ...] = ()
    evidence: str = ""
    proof: str = ""

    @property
    def ok(self) -> bool:
        return self.verdict == PASS


def find_project(root: Path) -> Project:

    root = root.resolve()
    try:
        text = (root / "ProjectSettings" / "ProjectVersion.txt").read_text(encoding="utf-8")
    except OSError as exc:
        message = f"{root} is not a Unity project (no ProjectSettings/ProjectVersion.txt)"
        raise UnityError(message) from exc
    found = re.search(r"^m_EditorVersion:\s*(\S+)", text, re.MULTILINE)
    if found is None:
        message = f"{root}: ProjectVersion.txt names no m_EditorVersion"
        raise UnityError(message)
    return Project(root, found.group(1))


def editor_for(project: Project, ambient: Mapping[str, str]) -> Path:

    binary = Path(ambient[EDITOR_ENV]) if ambient.get(EDITOR_ENV) else HUB / project.version / "Unity.app" / "Contents" / "MacOS" / "Unity"
    if not binary.is_file():
        message = f"no Unity Editor {project.version} at {binary}; install it (`unity install {project.version}`) or set {EDITOR_ENV}"
        raise UnityError(message)
    return binary


def launch(argv: tuple[str, ...], env: Mapping[str, str], timeout: float) -> int | None:

    project = Path(argv[argv.index("-projectPath") + 1])
    outputs = tuple(Path(argv[argv.index(flag) + 1]).parent for flag in ("-logFile", "-testResults", "-yoseOut") if flag in argv)
    for folder in outputs:
        folder.mkdir(parents=True, exist_ok=True)
    code, output = repo_box.run(
        argv, project, options=repo_box.LaunchOptions(env=env, timeout=timeout, writable=tuple(dict.fromkeys(outputs)))
    )
    if code == _BOX_DENIED:
        raise UnityError(output)
    return code


def scan(log: str) -> tuple[str, tuple[str, ...]]:

    kind = next((name for name, pattern in _MARKERS if pattern.search(log)), "")
    errors = tuple(dict.fromkeys(line.strip() for line in _COMPILE_LINE.findall(log)))
    return kind, errors


@dataclass(frozen=True, slots=True)
class _Ran:
    code: int | None
    seconds: float
    log: Path
    nonce: str


@dataclass(frozen=True, slots=True)
class Editor:
    project: Project
    binary: Path
    env: Mapping[str, str]
    out: Path
    target: str = ""
    workers: int = 0
    launch: Launch = launch

    def compile(self, timeout: float) -> Outcome:

        probe = (self.project.root / PROBE).is_file()
        proof = self.out / f"compile-{secrets.token_hex(6)}.json"
        extra = ("-executeMethod", "YoseFactory.Probe.Ready", "-yoseOut", str(proof)) if probe else ()
        ran = self._start("compile", ("-quit", "-nographics", *extra), timeout)
        judged = self._common("compile", ran, allowed=(0,))
        if judged is not None:
            return judged
        if probe and not _proved(proof, ran.nonce):
            return self._outcome("compile", ERROR, "no-proof", ran)
        return self._outcome("compile", PASS, "", ran, proof="probe" if probe else "exit")

    def tests(self, platform: str, timeout: float, *, only: str = "") -> Outcome:

        if platform not in {"EditMode", "PlayMode"}:
            message = f"platform must be EditMode or PlayMode, not {platform!r}"
            raise UnityError(message)
        verb = f"test-{platform.lower()}"
        results = self.out / f"{verb}-{secrets.token_hex(6)}.xml"
        extra = ["-runTests", "-testPlatform", platform, "-testResults", str(results)]
        extra += ["-nographics"] if platform == "EditMode" else []
        extra += ["-testFilter", only] if only else []
        ran = self._start(verb, tuple(extra), timeout)
        judged = self._common(verb, ran, allowed=(0, 2))
        if judged is not None:
            return judged
        read = _results(results)
        if read is None:
            return self._outcome(verb, ERROR, "no-results", ran)
        counts, failures = read
        if counts["total"] == 0:
            return self._outcome(
                verb,
                ERROR,
                "no-tests",
                ran,
                evidence=str(results),
                total=counts["total"],
                passed=counts["passed"],
                failed=counts["failed"],
                skipped=counts["skipped"],
            )
        if counts["failed"] or failures:
            return self._outcome(
                verb,
                FAIL,
                "tests",
                ran,
                failures=failures,
                evidence=str(results),
                total=counts["total"],
                passed=counts["passed"],
                failed=counts["failed"],
                skipped=counts["skipped"],
            )
        if ran.code != 0:
            return self._outcome(
                verb,
                ERROR,
                "abort",
                ran,
                evidence=str(results),
                total=counts["total"],
                passed=counts["passed"],
                failed=counts["failed"],
                skipped=counts["skipped"],
            )
        return self._outcome(
            verb,
            PASS,
            "",
            ran,
            evidence=str(results),
            proof="results",
            total=counts["total"],
            passed=counts["passed"],
            failed=counts["failed"],
            skipped=counts["skipped"],
        )

    def shot(self, png: Path, timeout: float, *, scene: str = "") -> Outcome:

        if not (self.project.root / PROBE).is_file():
            message = f"a screenshot needs the probe at {PROBE} in the project"
            raise UnityError(message)
        png.unlink(missing_ok=True)
        extra = ["-quit", "-executeMethod", "YoseFactory.Probe.Shot", "-yoseOut", str(png)]
        extra += ["-yoseScene", scene] if scene else []
        ran = self._start("shot", tuple(extra), timeout)
        judged = self._common("shot", ran, allowed=(0,))
        if judged is not None:
            return judged
        if not (png.is_file() and png.read_bytes()[: len(_PNG)] == _PNG):
            return self._outcome("shot", ERROR, "no-evidence", ran)
        return self._outcome("shot", PASS, "", ran, evidence=str(png), proof="file")

    def _start(self, verb: str, extra: tuple[str, ...], timeout: float) -> _Ran:
        self.out.mkdir(parents=True, exist_ok=True)
        nonce = secrets.token_hex(8)
        log = self.out / f"{verb}-{nonce}.log"
        argv = [str(self.binary), "-batchmode", "-projectPath", str(self.project.root), "-logFile", str(log), "-yoseNonce", nonce]
        argv += ["-buildTarget", self.target] if self.target else []
        argv += ["-job-worker-count", str(self.workers)] if self.workers else []
        started = time.monotonic()
        code = self.launch((*argv, *extra), self.env, timeout)
        return _Ran(code, round(time.monotonic() - started, 1), log, nonce)

    def _common(self, verb: str, ran: _Ran, *, allowed: tuple[int, ...]) -> Outcome | None:

        try:
            text = ran.log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        kind, errors = scan(text)
        if kind in {"licence", "locked"}:
            return self._outcome(verb, ERROR, kind, ran)
        if kind == "compile":
            return self._outcome(verb, FAIL, "compile", ran, errors=errors)
        if ran.code is None:
            return self._outcome(verb, ERROR, "timeout", ran)
        if ran.code < 0:
            return self._outcome(verb, ERROR, "crash", ran)
        if kind == "abort" or ran.code not in allowed:
            return self._outcome(verb, ERROR, "abort", ran)
        return None

    def _outcome(self, verb: str, verdict: str, kind: str, ran: _Ran, **more: Unpack[_OutcomeDetails]) -> Outcome:
        return Outcome(
            verb,
            verdict,
            kind,
            ran.seconds,
            ran.code,
            str(ran.log),
            errors=more.get("errors", ()),
            total=more.get("total", 0),
            passed=more.get("passed", 0),
            failed=more.get("failed", 0),
            skipped=more.get("skipped", 0),
            failures=more.get("failures", ()),
            evidence=more.get("evidence", ""),
            proof=more.get("proof", ""),
        )


def _proved(proof: Path, nonce: str) -> bool:

    try:
        said = json.loads(proof.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(said, dict) and said.get("nonce") == nonce and said.get("compiling") is False and said.get("failed") is False


def _results(path: Path) -> tuple[dict[str, int], tuple[Failure, ...]] | None:

    try:
        if path.stat().st_size > _MAX_XML:
            return None
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    if root.tag != "test-run":
        return None
    try:
        counts = {name: int(root.get(name, "0")) for name in ("total", "passed", "failed", "skipped")}
        counts["failed"] += int(root.get("inconclusive", "0"))
    except ValueError:
        return None
    failures = tuple(
        Failure(case.get("fullname") or case.get("name") or "?", (case.findtext("failure/message") or "").strip())
        for case in root.iter("test-case")
        if case.get("result") in {"Failed", "Inconclusive"}
    )
    return counts, failures


def render(outcome: Outcome, *, shown: int = _SHOWN) -> str:

    head = f"unity {outcome.verb}: {outcome.verdict}" + (f" ({outcome.kind})" if outcome.kind else "") + f" in {outcome.seconds}s"
    lines = [head]
    if outcome.total:
        lines.append(f"tests: {outcome.passed} passed, {outcome.failed} failed, {outcome.skipped} skipped of {outcome.total}")
    lines += list(outcome.errors[:shown])
    for failure in outcome.failures[:shown]:
        first = "\n    ".join(failure.message.splitlines()[:4])
        lines.append(f"FAILED {failure.name}\n    {first}".rstrip())
    hidden = max(len(outcome.errors), len(outcome.failures)) - shown
    if hidden > 0:
        lines.append(f"... {hidden} more in {outcome.log}")
    if outcome.verdict == ERROR:
        lines.append(f"This says nothing about the change: the run itself did not hold ({outcome.kind}). Log: {outcome.log}")
    return "\n".join(lines)
