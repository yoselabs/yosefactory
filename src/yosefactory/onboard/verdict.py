"""Turn what was detected and measured into a verdict and an ordered list of what to fix first.

A test that fails every time here is *already failing*: it is set aside by name so a later run is judged on new failures
only. A test that both passed and failed is *flaky*. Neither blocks a repository; a check that cannot tell a new failure
from an old one does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.onboard.model import Finding, Measurement, Options, Step, TestRun, Verdict

if TYPE_CHECKING:
    from collections.abc import Sequence

    from any_repo_detect import Detection

__all__ = ["classify", "judge"]

_SLOW_S = 600
_BROKEN_SHARE = 0.25
_ORDER = {"blocker": 0, "warning": 1, "info": 2}


def classify(runs: Sequence[TestRun]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(already failing, flaky): failed in every run; or failed in some, or missing from some, of the runs."""
    names = set().union(*(r.tests for r in runs)) if runs else set()
    failing: list[str] = []
    flaky: list[str] = []
    most = max((len(r.tests) for r in runs), default=0)
    whole = [r for r in runs if len(r.tests) * 10 >= most * 9]  # a run that died early, or skipped what it had passed, says nothing
    for name in sorted(names):
        seen = [r.tests.get(name, "missing") for r in runs]
        if all(outcome == "failed" for outcome in seen):
            failing.append(name)
        elif "failed" in seen or any(name not in r.tests for r in whole):
            flaky.append(name)
    return tuple(failing), tuple(flaky)


def _how(step: Step) -> str:
    return "timed out" if step.exit_code is None else f"exit {step.exit_code}"


def _setup_findings(found: Detection, measured: Measurement | None) -> list[Finding]:
    out: list[Finding] = []
    if found.test is None:
        fix = "Tell onboarding the command with --test, or add a `test` recipe to a justfile or Makefile."
        out.append(Finding("blocker", "no-test-command", "No test command was found", "; ".join(found.notes), fix))
    if found.missing_tools:
        tools = ", ".join(found.missing_tools)
        out.append(
            Finding("blocker", "missing-tools", f"Not installed on this machine: {tools}", "", f"Install {tools}, then onboard again.")
        )
    if not found.locked:
        detail = "Two installs can differ, so a failure may come from a dependency that moved, not from the change."
        out.append(Finding("warning", "no-lock-file", "Dependencies are not locked", detail, "Commit a lock file."))
    for step in measured.install if measured else ():
        if not step.ok:
            title = f"Install failed ({_how(step)}): {' '.join(step.argv)}"
            out.append(Finding("blocker", "install-failed", title, step.tail[-1500:], f"Make it pass by hand first; log: {step.log}"))
    if measured and measured.build and not measured.build.ok:
        step = measured.build
        title = f"Build failed ({_how(step)}): {' '.join(step.argv)}"
        out.append(Finding("blocker", "build-failed", title, step.tail[-1500:], f"Make it pass by hand first; log: {step.log}"))
    return out


def _red_findings(runs: Sequence[TestRun], tests: int) -> list[Finding]:
    """A run that was red, or was killed, without naming a failing test: nothing explains it, so nothing can set it aside."""
    out: list[Finding] = []
    log = runs[0].step.log
    unexplained = [r for r in runs if r.step.exit_code is None or (r.step.exit_code != 0 and not r.failed)]
    if unexplained:
        what = "every time" if len(unexplained) == len(runs) else f"in {len(unexplained)} of {len(runs)} runs"
        tail = unexplained[0].step.tail[-1500:]
        if not tests:
            detail = "It names no tests, so a failure an agent causes cannot be told from the ones already there.\n" + tail
            out.append(Finding("blocker", "red-unnamed", f"The check fails {what} before any change", detail, f"Make it green; log: {log}"))
        else:
            detail = (
                "No test it reported failed in those runs, so something else did: lint, types, a coverage floor, a crash or a timeout.\n"
            )
            title = f"The check fails {what}, but not in a test"
            out.append(Finding("blocker", "red-outside-tests", title, detail + tail, f"Log: {unexplained[0].step.log}"))
    if not tests and not unexplained:
        detail = "Onboarding could not read individual tests from this command, so already-failing and flaky tests cannot be named."
        out.append(Finding("warning", "exit-code-only", "The check is judged by its exit code only", detail))
    if any(r.step.ok and r.failed for r in runs):
        swallowed = next(r for r in runs if r.step.ok and r.failed)
        detail = "Tests failed and the command still exited 0: " + ", ".join(sorted(swallowed.failed)[:5])
        out.append(
            Finding("blocker", "failures-swallowed", "The check passes while tests fail", detail, "Remove whatever hides the exit code.")
        )
    return out


def _run_findings(runs: Sequence[TestRun], failing: tuple[str, ...], flaky: tuple[str, ...], options: Options) -> list[Finding]:
    out: list[Finding] = []
    codes = [r.step.exit_code for r in runs]
    tests = max(len(r.tests) for r in runs)
    if all(code is None for code in codes):
        fix = "Raise --timeout-s, or give a faster command with --test."
        return [Finding("blocker", "tests-timeout", f"The tests did not finish in {options.timeout_s:.0f}s", runs[0].step.tail[-800:], fix)]
    out += _red_findings(runs, tests)
    if tests and len(failing) > _BROKEN_SHARE * tests:
        detail = "With this many broken there is little left to hold a change to."
        out.append(
            Finding(
                "blocker",
                "mostly-broken",
                f"{len(failing)} of {tests} tests already fail",
                detail,
                "Fix the environment or the suite first.",
            )
        )
    elif failing:
        detail = "They are set aside by name: a run passes when nothing else fails. " + ", ".join(failing[:8])
        fix = "Fix them, or accept the baseline; they are per machine and may pass elsewhere."
        out.append(Finding("warning", "already-failing", f"{len(failing)} test(s) already fail on this machine", detail, fix))
    if flaky:
        detail = "They passed in some runs and failed in others, so their failure is ignored: " + ", ".join(flaky[:8])
        out.append(
            Finding("warning", "flaky", f"{len(flaky)} flaky test(s)", detail, "Fix or delete them; each one is a hole in the check.")
        )
    full = [r for r in runs if len(r.tests) * 10 >= tests * 9]
    if tests and any(r.step.ok for r in runs if r not in full):
        detail = (
            f"{len(runs) - len(full)} of {len(runs)} runs passed while running far fewer tests: the check remembers what passed and "
            "skips it. Those runs measured nothing, so flaky tests were looked for in the remaining run(s) only."
        )
        out.append(Finding("warning", "repeats-skipped", "The check skips tests that already passed", detail))
    if len(full) < 2:
        fix = "Give a command that always runs every test, or a larger --budget-s."
        out.append(Finding("warning", "one-run", "The tests ran in full once, so flakiness was not measured", "", fix))
    slowest = max(r.step.seconds for r in runs)
    if slowest > _SLOW_S:
        detail = "Every attempt of every task pays this."
        out.append(
            Finding(
                "warning", "slow", f"One run of the check takes {slowest / 60:.0f} minutes", detail, "Offer a faster subset as the gate."
            )
        )
    return out


def _canary_findings(measured: Measurement) -> list[Finding]:
    woke = max((c.tests for c in measured.canaries), default=0)
    if woke and not any(r.tests for r in measured.runs) and all(r.step.ok for r in measured.runs):
        detail = (
            f"On the unchanged tree it reported no tests and passed; with one file changed it ran {woke}. It tests only what "
            "changed, so nothing was measured: which tests already fail or are flaky is unknown."
        )
        return [
            Finding(
                "blocker",
                "vacuous",
                "The check runs no tests until a file changes",
                detail,
                "Give the command that runs every test with --test.",
            )
        ]
    judged = [c for c in measured.canaries if c.noticed is not None]
    missed = [c.path for c in judged if not c.noticed]
    if not judged:
        return []
    if len(missed) == len(judged):
        detail = "Each of these files was replaced with text that cannot run, and the check did not change: " + ", ".join(missed)
        fix = "The check does not exercise the code. Point --test at the command that does."
        return [Finding("blocker", "blind", "The check passes when the code is broken", detail, fix)]
    if missed:
        detail = f"{len(judged) - len(missed)} of {len(judged)} broken files were noticed. Not noticed: " + ", ".join(missed)
        return [Finding("warning", "blind-spots", "The check does not look at some source files", detail, "Add tests that load them.")]
    return [Finding("info", "canaries-noticed", f"All {len(judged)} deliberately broken files were noticed")]


def judge(found: Detection, measured: Measurement | None, options: Options) -> Verdict:
    """The verdict for a repository; with ``measured`` None (look only) it is ``not_measured`` unless something already blocks."""
    findings = _setup_findings(found, measured)
    failing: tuple[str, ...] = ()
    flaky: tuple[str, ...] = ()
    runs = measured.runs if measured else ()
    if measured and runs:
        failing, flaky = classify(runs)
        findings += _run_findings(runs, failing, flaky, options)
        findings += _canary_findings(measured)
    findings += [Finding("info", "note", note) for note in (measured.notes if measured else ())]
    findings.sort(key=lambda f: _ORDER[f.severity])
    if any(f.severity == "blocker" for f in findings):
        state = "not_ready"
    elif not runs:
        state = "not_measured"
    else:
        state = "ready_with_baseline" if failing or flaky else "ready"
    durations: dict[str, float] = {}
    for run in runs:
        for name, seconds in run.seconds_by_test.items():
            durations[name] = max(seconds, durations.get(name, 0.0))
    slowest = tuple(sorted(durations.items(), key=lambda kv: -kv[1])[:5])
    seconds = max((r.step.seconds for r in runs), default=0.0)
    return Verdict(state, tuple(findings), failing, flaky, max((len(r.tests) for r in runs), default=0), seconds, slowest)
