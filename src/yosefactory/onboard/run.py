"""Onboard one repository end to end, and later check a run against the baseline onboarding recorded.

The measuring happens in a throwaway clone, so the person's checkout is never touched and uncommitted work is not measured;
``in_place`` is for a checkout that is too expensive to make twice.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from any_repo_detect import Command, Detection, Given, detect, override

from yosefactory.git_env import for_repo
from yosefactory.onboard import report
from yosefactory.onboard.measure import Run, _run, measure, run_tests
from yosefactory.onboard.model import Measurement, Options, TestRun, Verdict
from yosefactory.onboard.verdict import judge

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["BASELINE", "CheckResult", "Onboarding", "check", "onboard"]

BASELINE = Path(".yose") / "onboard" / "baseline.json"
_RED = {"red-unnamed", "red-outside-tests", "vacuous"}
_FALLBACKS = 2


@dataclass(frozen=True, slots=True)
class Onboarding:
    name: str
    commit: str
    out: Path
    found: Detection
    measured: Measurement | None
    verdict: Verdict
    fallbacks: tuple[tuple[Command, Verdict], ...] = ()  # the next test commands, measured because the one before was red


@dataclass(frozen=True, slots=True)
class CheckResult:
    """A run judged against the baseline: ``ok`` when nothing failed that was not already failing or flaky."""

    ok: bool
    reason: str
    new_failures: tuple[str, ...] = ()
    fixed: tuple[str, ...] = ()
    exit_code: int | None = None
    log: str = ""


def _is_url(target: str) -> bool:
    return "://" in target or target.startswith("git@")


def _git(args: tuple[str, ...], cwd: Path, ambient: Mapping[str, str]) -> str:
    done = subprocess.run(("git", *args), cwd=cwd, env=for_repo(ambient), check=False, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def _checkout(target: str, scratch: Path, ambient: Mapping[str, str], *, in_place: bool) -> Path:
    work = scratch / "work"
    if _is_url(target):
        subprocess.run(("git", "clone", "-q", "--depth", "1", target, str(work)), env=for_repo(ambient), check=True)
        return work
    repo = Path(target).resolve()
    if in_place:
        return repo
    if (repo / ".git").exists():
        subprocess.run(("git", "clone", "-q", "--no-hardlinks", str(repo), str(work)), env=for_repo(ambient), check=True)
    else:
        shutil.copytree(repo, work, symlinks=True, ignore=shutil.ignore_patterns(".yose"))
    return work


def _files(work: Path, ambient: Mapping[str, str]) -> tuple[str, ...]:
    listed = _git(("ls-files",), work, ambient)
    if listed:
        return tuple(listed.splitlines())
    return tuple(str(p.relative_to(work)) for p in work.rglob("*") if p.is_file() and ".git" not in p.parts)


def _write(out: Path, result: Onboarding) -> None:
    out.mkdir(parents=True, exist_ok=True)
    proposed = report.settings(result.found, result.verdict, commit=result.commit)
    page = report.markdown(result.name, result.found, result.measured, result.verdict, commit=result.commit, proposed=proposed)
    for command, verdict in result.fallbacks:
        page += report.fallback(command, verdict)
    (out / "report.md").write_text(page, encoding="utf-8")
    (out / "yose.toml").write_text(proposed, encoding="utf-8")
    if result.measured is not None and result.measured.runs:
        probe = str(out / "probe")
        argv = tuple(part.replace(probe, "{probe}") for part in result.measured.runs[-1].step.argv)
        (out / "baseline.json").write_text(report.baseline(result.verdict, commit=result.commit, argv=argv), encoding="utf-8")
    raw = {"name": result.name, "commit": result.commit, "found": asdict(result.found), "verdict": asdict(result.verdict)}
    (out / "report.json").write_text(json.dumps(raw, indent=2, default=str) + "\n", encoding="utf-8")


def onboard(
    target: str,
    *,
    ambient: Mapping[str, str],
    options: Options | None = None,
    out: Path | None = None,
    look_only: bool = False,
    in_place: bool = False,
    install: str = "",
    build: str = "",
    test: str = "",
    run: Run = _run,
) -> Onboarding:
    """Detect, measure and judge ``target`` (a folder or a git URL) and write report.md, yose.toml and baseline.json to ``out``.

    ``out`` defaults to ``<repo>/.yose/onboard`` for a folder and ``./.yose/onboard/<name>`` for a URL. ``look_only`` reads the
    repository and runs none of its code.
    """
    options = options or Options()
    name = target.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") if _is_url(target) else Path(target).resolve().name
    home = Path.cwd() / ".yose" if _is_url(target) else Path(target).resolve() / ".yose"
    out = out or (home / "onboard" / name if _is_url(target) else home / "onboard")
    out.mkdir(parents=True, exist_ok=True)
    if out.is_relative_to(home) and not (home / ".gitignore").exists():
        (home / ".gitignore").write_text("*\n", encoding="utf-8")
    (out / "baseline.json").unlink(missing_ok=True)  # an old baseline must not outlive an onboarding that could not measure
    scratch = Path(tempfile.mkdtemp(prefix="yose-onboard-")).resolve()  # resolved: test ids are paths relative to the checkout
    try:
        work = Path(target).resolve() if look_only and not _is_url(target) else _checkout(target, scratch, ambient, in_place=in_place)
        commit = _git(("rev-parse", "HEAD"), work, ambient)
        found = override(detect(work), work, Given(install=install, build=build, test=test))
        measured = None
        if not look_only and not found.missing_tools and found.test is not None:
            measured = measure(work, found, out, options, ambient=ambient, files=_files(work, ambient), run=run)
        verdict = judge(found, measured, options)
        fallbacks: list[tuple[Command, Verdict]] = []
        last = verdict
        for other in [c for phase, c in found.others if phase == "test"][:_FALLBACKS]:
            if not {f.code for f in last.blockers} & _RED:
                break
            narrow = replace(found, install=(), build=None, test=other)
            folder = out / f"fallback-{len(fallbacks) + 1}"
            again = measure(work, narrow, folder, options, ambient=ambient, files=_files(work, ambient), run=run)
            last = judge(narrow, again, options)
            fallbacks.append((other, last))
        result = Onboarding(name, commit, out, found, measured, verdict, tuple(fallbacks))
        _write(out, result)
        return result
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _find_baseline(repo: Path) -> Path | None:
    return next((p / BASELINE for p in (repo, *repo.parents) if (p / BASELINE).is_file()), None)


def check(repo: Path, *, ambient: Mapping[str, str], timeout_s: float = 900, baseline: Path | None = None, run: Run = _run) -> CheckResult:
    """Run the baseline's test command in ``repo`` and pass when nothing fails beyond what onboarding recorded.

    The baseline is ``.yose/onboard/baseline.json`` in ``repo`` or a folder above it (a slot sits inside its repository).
    Logs and probe files go to a temporary folder, so the checkout stays clean.
    """
    repo = repo.resolve()
    file = baseline or _find_baseline(repo)
    if file is None:
        return CheckResult(ok=False, reason="no baseline: run `yose onboard` on this repository first")
    data: object = json.loads(file.read_text(encoding="utf-8"))
    record = {str(k): v for k, v in data.items()} if isinstance(data, dict) else {}
    argv, known, flaky = record.get("test"), record.get("known_failing"), record.get("flaky")
    if not isinstance(argv, list) or not argv or not isinstance(known, list) or not isinstance(flaky, list):
        return CheckResult(ok=False, reason=f"unreadable baseline: {file}")
    if record.get("state") == "not_ready":
        return CheckResult(ok=False, reason=f"the baseline says this repository is not ready: read {file.parent / 'report.md'}")
    accepted = {str(n) for n in known} | {str(n) for n in flaky}
    out = Path(tempfile.mkdtemp(prefix="yose-check-")).resolve()
    result = run_tests(repo, tuple(str(a) for a in argv), out, Options(timeout_s=timeout_s), ambient=ambient, run=run)
    verdict = _compare(result, accepted, [str(n) for n in known], record.get("tests"), timeout_s)
    if verdict.ok:
        shutil.rmtree(out, ignore_errors=True)
    return verdict


def _compare(result: TestRun, accepted: set[str], known: list[str], before: object, timeout_s: float) -> CheckResult:
    code, log = result.step.exit_code, result.step.log
    new = tuple(sorted(result.failed - accepted))
    fixed = tuple(sorted(n for n in known if result.tests.get(n) == "passed"))
    reason = ""
    if code is None:
        reason = f"timed out after {timeout_s:.0f}s"
    elif new:
        reason = f"{len(new)} new failure(s)"
    elif isinstance(before, int) and len(result.tests) * 2 < before:
        reason = (
            f"only {len(result.tests)} of the baseline's {before} tests ran (exit {code}): the run did not do its job\n{result.step.tail}"
        )
    elif code != 0 and not result.failed:
        reason = f"exit {code} with no failing test: something outside the tests failed\n{result.step.tail}"
    if reason:
        return CheckResult(ok=False, reason=reason, new_failures=new, fixed=fixed, exit_code=code, log=log)
    reason = "green" if code == 0 else f"only the {len(result.failed)} failure(s) the baseline already has"
    return CheckResult(ok=True, reason=reason, fixed=fixed, exit_code=code)
