from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from any_agent import (
    AttemptResult,
    CodexAccess,
    CodexApproval,
    CodexHarness,
    CodexSandbox,
    LaunchInputs,
    OpenCodeHarness,
    PiAccess,
    PiHarness,
    RunHooks,
    finish_attempt,
    run,
)
from any_sandbox import wrap

from yosefactory.box import environment, seal
from yosefactory.credits import CreditsAwareClaude

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from any_agent import Evidence, Harness, LiveSink, Summary
    from any_sandbox import Box

_STOPPED_STATES = ("stopped", "interrupted")

__all__ = ["ADAPTERS", "Adapter", "AgentReport", "Context", "Launch", "Place", "Usage", "Verdict", "adapter"]

type Place = Literal["direct", "sandbox"]
type Verdict = Literal["ok", "refused", "denied", "limit", "credit", "budget", "login", "timeout", "stopped", "failed"]

_BASE = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK")
_STOP = "caller"
_REFUSALS = ("refusal", "content-filter", "content_filter")


@dataclass(frozen=True, slots=True)
class Launch:
    cwd: Path
    prompt: str
    timeout_s: float
    model: str = ""
    effort: str = ""
    budget_usd: float | None = None
    resume: str | None = None
    place: Place | None = None
    settings: str = ""
    stop: Callable[[], bool] | None = None
    live: LiveSink | None = None
    hooks: RunHooks | None = None
    credits: bool = True
    box: Box | None = None
    codex_sandbox: str = ""
    read_only: bool = False
    session: str = ""
    auth: str = "subscription"
    api_key_env: str = "ANTHROPIC_API_KEY"


@dataclass(frozen=True, slots=True)
class Usage:
    input: int | None = None
    cached: int | None = None
    output: int | None = None
    reasoning: int | None = None
    requests: int | None = None
    incomplete: bool | None = None
    cache_write: int | None = None


@dataclass(frozen=True, slots=True)
class Context:
    tokens: int | None = None
    peak_tokens: int | None = None
    window_tokens: int | None = None
    compactions: int | None = None


@dataclass(frozen=True, slots=True)
class AgentReport:
    kind: str
    state: str
    verdict: Verdict
    text: str = ""
    reason: str = ""
    detail: str = ""
    usage: Usage = field(default_factory=Usage)
    cost_usd: float | None = None
    context: Context = field(default_factory=Context)
    exhausted: bool = False
    resets_at: float | None = None
    denials: tuple[str, ...] = ()
    ref: str | None = None
    model: str = ""
    harness_version: str = ""
    seconds: float = 0.0
    on_credits: bool = False
    notice: str = ""
    raw: AttemptResult | None = field(default=None, repr=False, compare=False)
    turns: int | None = None

    @property
    def ok(self) -> bool:
        return self.verdict == "ok"


@dataclass(frozen=True, slots=True)
class Adapter:
    kind: str
    exe: str
    keep: tuple[str, ...]
    places: tuple[Place, ...]
    harness: Callable[[dict[str, str], Path], Harness]
    inputs: Callable[[Launch, Place, dict[str, str], str], LaunchInputs]
    cost: Callable[[Summary], float | None]

    def env(self, environ: Mapping[str, str]) -> dict[str, str]:

        return {k: environ[k] for k in (*_BASE, *self.keep) if k in environ}

    def place(self, launch: Launch) -> Place:
        place = launch.place or self.places[0]
        if place not in self.places:
            message = f"{self.kind} cannot run {place}: it runs {' or '.join(self.places)}"
            raise ValueError(message)
        return place

    def start(
        self,
        launch: Launch,
        environ: Mapping[str, str],
        *,
        exe: str = "",
        base: Mapping[str, str] | None = None,
        key: Mapping[str, str] | None = None,
    ) -> AgentReport:

        env = self.env(environ) if base is None else {**base, **{k: environ[k] for k in self.keep if k in environ}}
        env = {**env, **(key or {})}
        place = self.place(launch)
        with tempfile.TemporaryDirectory(prefix=f"yose-{self.kind}-") as scratch:
            if launch.box is not None:
                env = environment(launch.box, self.kind, env)
                if self.kind != "claude":
                    env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
                env["TMPDIR"] = scratch
                for name in ("UV_CACHE_DIR", "XDG_CACHE_HOME"):
                    env[name] = str(Path(scratch) / name.lower())
            harness = self.harness(env, Path(scratch))
            inputs = self.inputs(launch, place, env, exe or self.exe)
            stop, began = launch.stop, time.monotonic()

            def gone() -> tuple[str, str] | None:
                if stop is not None and stop():
                    return _STOP, "the factory asked the run to stop"
                if not launch.credits and getattr(harness, "on_credits", False):
                    return "credit", "the plan began billing usage credits and this license does not allow them"
                return None

            review_dir = (_review_dir(launch.cwd),) if launch.read_only else ()
            spec = harness.launch_spec(inputs)
            if launch.box is not None:
                executable = shutil.which(spec.argv[0], path=env.get("PATH", ""))
                path = Path(executable) if executable else Path(spec.argv[0])
                argv = [str(path if path.parent.name == "shims" else path.resolve()), *spec.argv[1:]]
                boundary = replace(
                    launch.box,
                    writable=(*review_dir, Path(scratch)) if launch.read_only else (*launch.box.writable, Path(scratch)),
                    frozen=(*launch.box.frozen, launch.cwd.resolve()) if launch.read_only else launch.box.frozen,
                    reopened=(*launch.box.reopened, Path(scratch), *review_dir),
                )
                spec = replace(spec, argv=seal(wrap(boundary, argv), boundary))
            result = finish_attempt(
                harness,
                lambda: run(harness, spec, launch.timeout_s, launch.hooks or RunHooks(), live=launch.live, gone=gone),
                env,
            )
            billed = getattr(harness, "on_credits", False) is True
            notice = (
                f"Codex has no spending cap: this launch ran uncapped. The run's ${launch.budget_usd:g} left is checked "
                "only between launches, and only against launches that reported a cost."
                if self.kind == "codex" and launch.budget_usd is not None
                else ""
            )
            return replace(
                self.report(result, harness.evidence),
                seconds=round(time.monotonic() - began, 3),
                raw=result,
                on_credits=billed,
                notice=notice,
            )

    def report(self, result: AttemptResult, evidence: Evidence | None = None) -> AgentReport:

        summary = result.summary
        raw = result.raw
        asked = raw is not None and raw.watch.why == _STOP
        state = "stopped" if asked else result.outcome.state
        denials = tuple(f"{d.tool}: {d.reason or d.kind}" for d in (evidence.denials if evidence else ()))
        limit = next((r for r in summary.rate_limits if r.exhausted), None)
        cls = result.outcome.classification
        exhaustion = cls.exhaustion if cls is not None else "none"
        counts = summary.usage()
        final = evidence.final if evidence and evidence.final else {}
        errors = _errors(final)
        subtype = _text(final.get("subtype"))
        capped = subtype == "error_max_budget_usd"

        text = evidence.last if self.kind == "claude" and evidence is not None and not evidence.final else summary.text
        early = subtype.startswith("error_") and not capped and state == "done"
        if early:
            state = "failed"
        return AgentReport(
            kind=self.kind,
            state=state,
            verdict="budget"
            if capped and not asked
            else _verdict(state, result.outcome.reason, exhaustion, refused=bool(summary.refusal) or _refused(evidence)),
            text="" if errors else text,
            reason="" if asked else "budget_exhausted" if capped else subtype if early else result.outcome.reason,
            detail="" if asked else errors or result.outcome.detail,
            usage=Usage(
                counts.input, counts.cached, counts.output, counts.reasoning, counts.requests, counts.incomplete, _cache_write(summary)
            )
            if counts
            else Usage(),
            cost_usd=self.cost(summary),
            context=_context(summary),
            exhausted=exhaustion == "window_exhausted" or limit is not None,
            resets_at=limit.resets_at if limit else None,
            denials=denials,
            ref=_text(summary.res.get("ref")) or (evidence.ref if evidence else None),
            model=summary.model,
            harness_version=summary.harness_version,
            turns=_whole(summary.res.get("turns")),
        )


def _verdict(state: str, reason: str, exhaustion: str, *, refused: bool) -> Verdict:
    if state in _STOPPED_STATES:
        return "stopped"
    if refused:
        return "refused"
    if state == "done":
        return "ok"
    by_reason: dict[str, Verdict] = {
        "credit_exhausted": "credit",
        "rate_limited": "limit",
        "logged_out": "login",
        "timeout": "timeout",
        "hung": "timeout",
        "secrets": "denied",
    }
    if reason in by_reason:
        return by_reason[reason]
    spent: dict[str, Verdict] = {"credit_exhausted": "credit", "window_exhausted": "limit"}
    return spent.get(exhaustion, "failed")


def _refused(evidence: Evidence | None) -> bool:

    final = evidence.final if evidence and evidence.final else {}
    return bool(evidence and evidence.refusal) or _text(final.get("stop_reason")) in _REFUSALS


def _cache_write(summary: Summary) -> int | None:

    acct = summary.res.get("acct")
    return _whole(acct.get("cache_write")) if isinstance(acct, dict) else None


def _errors(final: Mapping[str, object]) -> str:
    errors = final.get("errors")
    if isinstance(errors, list) and "result" not in final:
        entries: list[object] = errors
        return "; ".join(e for e in entries if isinstance(e, str))
    return ""


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _whole(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _context(summary: Summary) -> Context:

    typed: object = getattr(summary, "context", None)
    if typed is not None:
        return Context(*(_whole(getattr(typed, name, None)) for name in ("tokens", "peak_tokens", "window_tokens", "compactions")))
    k = summary.res.get("context_k")
    return Context(tokens=round(k * 1000) if isinstance(k, int | float) and not isinstance(k, bool) else None)


def _reported_cost(summary: Summary) -> float | None:
    return summary.cost


def _opencode_cost(summary: Summary) -> float | None:

    acct = summary.res.get("acct")
    source = acct.get("cost_source") if isinstance(acct, dict) else None
    if source == "free":
        return summary.cost
    return summary.cost if source == "harness" and summary.cost else None


def _pi_cost(summary: Summary) -> float | None:

    steps = summary.res.get("steps")
    for step in steps if isinstance(steps, list) else ():
        usage = step.get("usage") if isinstance(step, dict) else None
        cost = usage.get("cost") if isinstance(usage, dict) else None
        if isinstance(cost, dict) and isinstance(cost.get("total"), int | float) and cost["total"]:
            return summary.cost
    return None


def _common(launch: Launch, env: dict[str, str], exe: str) -> LaunchInputs:
    return LaunchInputs(
        exe=exe,
        cwd=str(launch.cwd),
        model=launch.model,
        effort=launch.effort,
        prompt=launch.prompt,
        env=env,
        write=not launch.read_only,
        resume=launch.resume,
    )


def _claude(launch: Launch, place: Place, env: dict[str, str], exe: str) -> LaunchInputs:

    if place == "sandbox" and not launch.settings:
        message = "claude cannot run sandbox without settings: pass Claude's sandbox settings JSON, or it would run direct"
        raise ValueError(message)
    return replace(
        _common(launch, env, exe),
        settings=launch.settings,
        budget_usd=launch.budget_usd,
        session=launch.session,
        auth=launch.auth,
        api_key_env=launch.api_key_env,
    )


def _codex(launch: Launch, place: Place, env: dict[str, str], exe: str) -> LaunchInputs:

    access = (
        CodexAccess(sandbox=CodexSandbox.READ_ONLY, approval=CodexApproval.NEVER)
        if launch.read_only
        else CodexAccess(sandbox=CodexSandbox.DANGER_FULL_ACCESS, approval=CodexApproval.NEVER)
        if place == "direct"
        else CodexAccess(sandbox=CodexSandbox(launch.codex_sandbox or "workspace-write"), approval=CodexApproval.NEVER, network=False)
    )
    return replace(_common(launch, env, exe), access_policy=access)


def _opencode(launch: Launch, _place: Place, env: dict[str, str], exe: str) -> LaunchInputs:
    return _common(launch, env, exe)


def _pi(launch: Launch, _place: Place, env: dict[str, str], exe: str) -> LaunchInputs:
    return replace(_common(launch, env, exe), access_policy=PiAccess())


ADAPTERS: Mapping[str, Adapter] = {
    a.kind: a
    for a in (
        Adapter(
            kind="claude",
            exe="claude",
            keep=("XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR"),
            places=("direct", "sandbox"),
            harness=lambda env, _scratch: CreditsAwareClaude(env=env),
            inputs=_claude,
            cost=_reported_cost,
        ),
        Adapter(
            kind="codex",
            exe="codex",
            keep=("CODEX_HOME",),
            places=("sandbox", "direct"),
            harness=lambda env, _scratch: CodexHarness(env=env),
            inputs=_codex,
            cost=_reported_cost,
        ),
        Adapter(
            kind="opencode",
            exe="opencode",
            keep=("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"),
            places=("sandbox",),
            harness=lambda env, scratch: OpenCodeHarness(root=scratch, env=env),
            inputs=_opencode,
            cost=_opencode_cost,
        ),
        Adapter(
            kind="pi",
            exe="pi",
            keep=("PI_CODING_AGENT_DIR", "PI_CODING_AGENT_SESSION_DIR"),
            places=("direct",),
            harness=lambda env, _scratch: PiHarness(env=env),
            inputs=_pi,
            cost=_pi_cost,
        ),
    )
}


def adapter(kind: str) -> Adapter:
    try:
        return ADAPTERS[kind]
    except KeyError:
        message = f"no agent {kind!r}: {', '.join(ADAPTERS)}"
        raise ValueError(message) from None


def _review_dir(slot: Path) -> Path:
    folder = slot / ".yose" / "review"
    for path in (folder.parent, folder):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            message = f"review folder must be a directory, not a symlink or file: {path}"
            raise ValueError(message)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    return folder.resolve()
