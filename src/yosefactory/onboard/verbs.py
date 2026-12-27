"""Onboarding's verbs, declared here so the factory's interface only has to include them."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import verbs

from yosefactory.onboard.model import Options
from yosefactory.onboard.report import HEADLINES
from yosefactory.onboard.run import check, onboard

__all__ = ["ALIASES", "OnboardVerbs"]

ALIASES = {"baseline_check": ("baseline", "check")}

type Plain = dict[str, object]


class OnboardVerbs:
    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Onboard a repository: detect, measure, verdict")
    def onboard(
        self,
        repo: str = ".",
        *,
        runs: int = 3,
        canaries: int = 3,
        timeout_s: int = 900,
        budget_s: int = 1800,
        install: str = "",
        build: str = "",
        test: str = "",
        wrap: str = "",
        out: str = "",
        look_only: bool = False,
        in_place: bool = False,
    ) -> verbs.Reply[Plain]:
        """Work out how ``repo`` (a folder or a git URL) installs, builds and tests, measure its checks, and say if it is ready.

        The tests run ``runs`` times in a throwaway clone to find tests that already fail or are flaky; ``canaries`` source
        files are broken on purpose to see whether the check notices. ``look_only`` runs nothing. ``install``, ``build`` and
        ``test`` replace what was detected. ``wrap`` goes in front of every command (a sandbox; ``{dir}`` is the clone).
        The report, proposed settings and baseline are written to ``out`` (default ``<repo>/.yose/onboard``).
        The command line exits 1 when the repository is not ready.
        """
        options = Options(runs=runs, canaries=canaries, timeout_s=timeout_s, budget_s=budget_s, wrap=tuple(shlex.split(wrap)))
        done = onboard(
            repo,
            ambient=dict(os.environ),
            options=options,
            out=Path(out).resolve() if out else None,
            look_only=look_only,
            in_place=in_place,
            install=install,
            build=build,
            test=test,
        )
        verdict = done.verdict
        answer: Plain = {
            "state": verdict.state,
            "summary": HEADLINES[verdict.state],
            "fix_first": [f"{f.severity}: {f.title}" for f in verdict.findings if f.severity != "info"],
            "test": list(done.found.test.argv) if done.found.test else [],
            "tests": verdict.tests,
            "already_failing": len(verdict.known_failing),
            "flaky": len(verdict.flaky),
            "seconds_per_run": round(verdict.seconds, 1),
            "also_measured": [{"test": list(c.argv), "state": v.state} for c, v in done.fallbacks],
            "report": str(done.out / "report.md"),
        }
        return verbs.Reply(answer, exit_code=1 if verdict.state == "not_ready" else 0)

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Run the tests and compare with the onboarding baseline")
    def baseline_check(self, repo: str = ".", timeout_s: int = 900) -> verbs.Reply[Plain]:
        """Run the test command onboarding recorded and pass when nothing fails beyond the already-failing and flaky tests.

        The command line exits 1 when it does not pass, so a workflow can use it as its gate.
        """
        result = check(Path(repo).resolve(), ambient=dict(os.environ), timeout_s=timeout_s)
        answer: Plain = {
            "ok": result.ok,
            "reason": result.reason,
            "new_failures": list(result.new_failures),
            "fixed": list(result.fixed),
            "exit_code": result.exit_code,
            "log": result.log,
        }
        return verbs.Reply(answer, exit_code=0 if result.ok else 1)
