"""Write onboarding's answer three ways: a page for a person, proposed settings, and the baseline a later check reads."""

from __future__ import annotations

import json
import platform
import shlex
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from yosefactory.onboard.model import Command, Detection, Measurement, Verdict

__all__ = ["HEADLINES", "baseline", "fallback", "machine", "markdown", "settings"]

HEADLINES = {
    "ready": "Ready: the check is green, repeatable and notices broken code.",
    "ready_with_baseline": "Ready, with a baseline: known failures are set aside by name and only new ones count.",
    "not_ready": "Not ready: fix the blockers below first.",
    "not_measured": "Looked only: nothing was run, so there is no verdict yet.",
}
_MARK = {"blocker": "BLOCKER", "warning": "Warning", "info": "Note"}
_LISTED = 30


def machine() -> str:
    """The machine a baseline belongs to: a test that fails on a Mac may pass on Linux."""
    return f"{platform.system().lower()}-{platform.machine().lower()}"


def _toml_list(argv: tuple[str, ...]) -> str:
    return "[" + ", ".join(json.dumps(part) for part in argv) + "]"


def settings(found: Detection, verdict: Verdict, *, commit: str) -> str:
    """The proposed ``yose.toml``: a proposal until a person commits it."""
    timeout = max(120, int(verdict.seconds * 3)) if verdict.seconds else 900
    steps = [c.argv for c in found.install]
    install = steps[0] if len(steps) == 1 else ("bash", "-c", " && ".join(shlex.join(argv) for argv in steps))
    run = ["", "[run]", f"install = {_toml_list(install)}  # the factory's install step reads this one command"] if steps else []
    lines = [
        f"# Proposed by `yose onboard` at commit {commit[:12] or 'unknown'} on {machine()}. A proposal: review it, then commit it.",
        "[repo]",
        f"kinds = {_toml_list(found.kinds)}",
        "install = [" + ", ".join(_toml_list(c.argv) for c in found.install) + "]",
        f"build = {_toml_list(found.build.argv) if found.build else '[]'}",
        f"test = {_toml_list(found.test.argv) if found.test else '[]'}",
        f"timeout_s = {timeout}  # three times the slowest measured run, at least 120",
        f"slots = {1 if 'unity' in found.kinds else 2}",
        *run,
        "",
        "[baseline]",
        "# Known failures are per machine and live in .yose/onboard/baseline.json, not here.",
        f"already_failing = {len(verdict.known_failing)}",
        f"flaky = {len(verdict.flaky)}",
    ]
    return "\n".join(lines) + "\n"


def baseline(verdict: Verdict, *, commit: str, argv: tuple[str, ...]) -> str:
    """The baseline file ``yose baseline check`` compares a later run with; ``argv`` is the command exactly as it was measured."""
    data = {
        "schema": "yose.baseline/1",
        "commit": commit,
        "machine": machine(),
        "state": verdict.state,
        "test": list(argv),
        "tests": verdict.tests,
        "seconds": round(verdict.seconds, 1),
        "known_failing": list(verdict.known_failing),
        "flaky": list(verdict.flaky),
    }
    return json.dumps(data, indent=2) + "\n"


def _command(label: str, command: Command | None) -> str:
    return f"| {label} | `{command.text}` | {command.source} |" if command else f"| {label} | (none) | |"


def _names(title: str, names: tuple[str, ...]) -> list[str]:
    if not names:
        return []
    more = [f"- ... and {len(names) - _LISTED} more (all are in baseline.json)"] if len(names) > _LISTED else []
    return ["", f"### {title} ({len(names)})", *(f"- `{name}`" for name in names[:_LISTED]), *more]


def _measured(measured: Measurement, verdict: Verdict) -> list[str]:
    lines = ["", "## What was measured", "", "| Step | Result | Seconds |", "|---|---|---|"]
    steps = [(f"install {at}", s) for at, s in enumerate(measured.install, 1)]
    steps += [("build", measured.build)] if measured.build else []
    for label, step in steps:
        lines.append(
            f"| {label} | {'ok' if step.ok else 'timed out' if step.exit_code is None else f'exit {step.exit_code}'} | {step.seconds:.0f} |"
        )
    for at, run in enumerate(measured.runs, 1):
        code = run.step.exit_code
        result = "timed out" if code is None else "green" if code == 0 else f"red (exit {code})"
        counts = f", {len(run.tests)} tests, {len(run.failed)} failed" if run.tests else ", no per-test detail"
        lines.append(f"| test run {at} | {result}{counts} | {run.step.seconds:.0f} |")
    lines += _names("Already failing", verdict.known_failing) + _names("Flaky", verdict.flaky)
    if verdict.slowest and verdict.slowest[0][1] >= 1:
        lines += ["", "### Slowest tests", *(f"- {seconds:.1f}s `{name}`" for name, seconds in verdict.slowest)]
    if measured.canaries:
        lines += ["", "### Canaries (source files broken on purpose)"]
        for canary in measured.canaries:
            mark = "not judged" if canary.noticed is None else "noticed" if canary.noticed else "NOT noticed"
            lines.append(f"- {mark}: `{canary.path}` ({canary.how})")
        lines.append("")
        lines.append("A noticed canary only proves the check loads that file; a missed one proves it does not.")
    return lines


def markdown(name: str, found: Detection, measured: Measurement | None, verdict: Verdict, *, commit: str, proposed: str) -> str:
    """The report a person reads: verdict first, then what to fix, then the evidence."""
    lines = [f"# Onboarding {name}", "", f"**{HEADLINES[verdict.state]}**", ""]
    lines.append(f"Commit `{commit[:12] or 'unknown'}`, measured on {machine()}. Kinds: {', '.join(found.kinds) or 'unknown'}.")
    if verdict.findings:
        lines += ["", "## Fix first" if verdict.blockers else "## Findings", ""]
        for at, finding in enumerate(verdict.findings, 1):
            lines.append(f"{at}. **{_MARK[finding.severity]}: {finding.title}**")
            detail = finding.detail.strip()
            if detail:
                head, _, rest = detail.partition("\n")
                lines.append(f"   {head}")
                if rest.strip():
                    lines += ["", "   ```", *(f"   {line}" for line in rest.strip().splitlines()[-25:]), "   ```"]
            if finding.fix:
                lines.append(f"   Fix: {finding.fix}")
    lines += ["", "## What was detected", "", "| Step | Command | Why |", "|---|---|---|"]
    lines += [_command(f"install {at}", c) for at, c in enumerate(found.install, 1)] or [_command("install", None)]
    lines += [_command("build", found.build), _command("test", found.test)]
    if found.others:
        lines += ["", "Other candidates: " + "; ".join(f"{phase}: `{c.text}` ({c.source})" for phase, c in found.others)]
    if found.ci:
        lines += ["", "What the repository's CI runs:", *(f"- `{line}`" for line in found.ci)]
    lines += [f"\n{note}" for note in found.notes]
    if measured:
        lines += _measured(measured, verdict)
    lines += ["", "## Proposed settings", "", "```toml", proposed.rstrip(), "```", ""]
    return "\n".join(lines)


def fallback(command: Command, verdict: Verdict) -> str:
    """A closing section: the check is red, so the next candidate was measured to show what a narrower gate would give."""
    counts = (
        f"{verdict.tests} tests, {len(verdict.known_failing)} already failing, {len(verdict.flaky)} flaky, {verdict.seconds:.0f}s a run."
    )
    lines = [
        f"## Also measured: `{command.text}`",
        "",
        f"The check above cannot be used as it is, so the next candidate ({command.source}) was measured too.",
        f"**{HEADLINES[verdict.state]}** {counts}",
        *(f"- {_MARK[f.severity]}: {f.title}" for f in verdict.findings if f.code != "note"),
        "",
        f"To use it as the gate until the full check is fixed: `yose onboard --test {json.dumps(command.text)}`."
        if verdict.state != "not_ready"
        else "It is not usable either.",
        "",
    ]
    return "\n".join(lines)
