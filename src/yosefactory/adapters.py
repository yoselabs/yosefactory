"""One adapter per agent CLI (claude, codex, opencode, pi): how the factory launches it and one report shape for what it did.

shelf's any-agent knows each CLI (argv, stream, outcome ladder). An adapter adds what the factory decides: the environment the
worker gets, what "direct on this machine" and "sandboxed" mean for that CLI, and how its result reads as an :class:`AgentReport`.
Every adapter must pass the same behaviour tests (``tests/conformance``).
"""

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

__all__ = ["ADAPTERS", "Adapter", "AgentReport", "Context", "Launch", "Place", "Usage", "Verdict", "adapter"]

type Place = Literal["direct", "sandbox"]
type Verdict = Literal["ok", "refused", "denied", "limit", "credit", "budget", "login", "timeout", "stopped", "failed"]

_BASE = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK")
_STOP = "caller"  # the word our stop request carries through any-agent's lane watcher
_REFUSALS = ("refusal", "content-filter", "content_filter")  # how a CLI's own stop reason names a model that declined


@dataclass(frozen=True, slots=True)
class Launch:
    """One launch, the same for every agent. ``resume`` is the session ref an earlier report gave; ``settings`` is Claude's own
    settings JSON (its sandbox, a guard hook); ``stop`` is asked while the run lives and ends it cleanly when it says yes."""

    cwd: Path
    prompt: str
    timeout_s: float
    model: str = ""
    effort: str = ""
    budget_usd: float | None = None
    resume: str | None = None
    place: Place | None = None  # None = the adapter's own default
    settings: str = ""
    stop: Callable[[], bool] | None = None
    live: LiveSink | None = None
    hooks: RunHooks | None = None
    credits: bool = True  # False: stop at the first report that the plan bills usage credits (only Claude Code reports it)
    box: Box | None = None
    codex_sandbox: str = ""  # Codex's own word for a sandboxed place (read-only | workspace-write); empty = workspace-write


@dataclass(frozen=True, slots=True)
class Usage:
    """Token counts of one launch. A count the CLI did not report is None, never 0."""

    input: int | None = None
    cached: int | None = None
    output: int | None = None
    reasoning: int | None = None
    requests: int | None = None
    incomplete: bool | None = None
    cache_write: int | None = None


@dataclass(frozen=True, slots=True)
class Context:
    """The model's context: the last request's input, the largest seen, the window size and how often the CLI compacted."""

    tokens: int | None = None
    peak_tokens: int | None = None
    window_tokens: int | None = None
    compactions: int | None = None


@dataclass(frozen=True, slots=True)
class AgentReport:
    """What one launch did, in one shape for every agent. ``verdict`` tells the ways of not finishing apart:

    ========  ==========================================================  ==========================================
    verdict   what happened                                               what the runner should do
    ========  ==========================================================  ==========================================
    ok        the agent finished                                          go on
    refused   the model declined the request (the CLI's own stop reason)  do not retry as is: other agent, or the owner
    denied    the run was stopped for touching a secret path              do not retry: the place or its rules must change
    limit     throttled; ``exhausted`` when a quota window is proven      wait until ``resets_at``, or switch agent
              spent, ``resets_at`` when the CLI says when it opens again
    credit    the account has no balance, or its spend cap is reached     switch agent; ask the owner
    budget    the cap this launch was given (``budget_usd``) was reached  stop and ask the owner; a retry spends again
    login     not signed in, or the key is missing or wrong               stop and ask the owner
    timeout   our deadline or the watchdog stopped a silent run           retry the same agent once
    stopped   we asked it to stop                                         nothing: the caller knows why
    failed    anything else (the CLI died, the API failed)                retry the same agent, then switch
    ========  ==========================================================  ==========================================

    ``denials`` lists refused tool calls even when the run finished. ``cost_usd`` is the CLI's own figure, None when it gave
    none (never 0 for unknown). ``ref`` resumes the session. ``seconds`` is the wall time of the launch.
    """

    kind: str
    state: str  # done | failed | stopped | interrupted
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
    on_credits: bool = False  # the plan billed usage credits during this launch
    notice: str = ""
    raw: AttemptResult | None = field(default=None, repr=False, compare=False)  # any-agent's own result, for a caller's ledger
    turns: int | None = None

    @property
    def ok(self) -> bool:
        return self.verdict == "ok"


@dataclass(frozen=True, slots=True)
class Adapter:
    """``keep`` names the environment variables the worker gets beside the base ones; ``places`` the places the CLI can run in,
    the first being its default; ``inputs`` turns a launch into any-agent's launch inputs."""

    kind: str
    exe: str
    keep: tuple[str, ...]
    places: tuple[Place, ...]
    harness: Callable[[dict[str, str], Path], Harness]
    inputs: Callable[[Launch, Place, dict[str, str], str], LaunchInputs]
    cost: Callable[[Summary], float | None]

    def env(self, environ: Mapping[str, str]) -> dict[str, str]:
        """The worker's environment: the allow-list only, so no key or token of the factory's own reaches it by accident."""
        return {k: environ[k] for k in (*_BASE, *self.keep) if k in environ}

    def place(self, launch: Launch) -> Place:
        place = launch.place or self.places[0]
        if place not in self.places:
            message = f"{self.kind} cannot run {place}: it runs {' or '.join(self.places)}"
            raise ValueError(message)
        return place

    def start(self, launch: Launch, environ: Mapping[str, str], *, exe: str = "", base: Mapping[str, str] | None = None) -> AgentReport:
        """Run one launch to its end and report it. Nothing is raised for a run that failed; a signal to this process still is.

        ``base`` is an environment the caller already cut down (the project's own allow-list for agents); the CLI's own names
        (``keep``) are added to it from ``environ``. Without it the adapter's allow-list is the whole environment.
        """
        env = self.env(environ) if base is None else {**base, **{k: environ[k] for k in self.keep if k in environ}}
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

            spec = harness.launch_spec(inputs)
            if launch.box is not None:
                executable = shutil.which(spec.argv[0], path=env.get("PATH", ""))
                path = Path(executable) if executable else Path(spec.argv[0])
                resolved = path if path.parent.name == "shims" else path.resolve()
                argv = [str(resolved), *spec.argv[1:]]
                boundary = replace(
                    launch.box, writable=(*launch.box.writable, Path(scratch)), reopened=(*launch.box.reopened, Path(scratch))
                )
                spec = replace(spec, argv=seal(wrap(boundary, argv), boundary))
            result = finish_attempt(
                harness,
                lambda: run(harness, spec, launch.timeout_s, launch.hooks or RunHooks(), live=launch.live, gone=gone),
                env,
            )
            billed = getattr(harness, "on_credits", False) is True
            notice = (
                f"Codex cannot enforce the requested budget of ${launch.budget_usd:g}; this launch ran without a budget cap."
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
        """Pure: any-agent's result (and the stream evidence, when the caller has it) as the factory's one shape."""
        summary, outcome = result.summary, result.outcome
        raw = result.raw
        asked = raw is not None and raw.watch.why == _STOP
        state = "stopped" if asked else outcome.state
        denials = tuple(f"{d.tool}: {d.reason or d.kind}" for d in (evidence.denials if evidence else ()))
        limit = next((r for r in summary.rate_limits if r.exhausted), None)
        cls = outcome.classification
        exhaustion = cls.exhaustion if cls is not None else "none"
        counts = summary.usage()
        final = evidence.final if evidence and evidence.final else {}
        errors = _errors(final)  # an error result of Claude has ``errors`` and no answer: any-agent's text is then raw stream
        subtype = _text(final.get("subtype"))
        capped = subtype == "error_max_budget_usd"
        # Without a final result Claude's summary.text is raw stdout; evidence.last is the parsed assistant message.
        text = evidence.last if self.kind == "claude" and evidence is not None and not evidence.final else summary.text
        early = subtype.startswith("error_") and not capped and state == "done"  # Claude says it stopped early, whatever is_error says
        if early:
            state = "failed"
        return AgentReport(
            kind=self.kind,
            state=state,
            verdict="budget"
            if capped and not asked
            else _verdict(state, outcome.reason, exhaustion, refused=bool(summary.refusal) or _refused(evidence)),
            text="" if errors else text,
            reason="" if asked else "budget_exhausted" if capped else subtype if early else outcome.reason,
            detail="" if asked else errors or outcome.detail,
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
    if state in ("stopped", "interrupted"):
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
    if reason in by_reason:  # what any-agent measured comes first: a timeout with a spent window on record is still a timeout
        return by_reason[reason]
    spent: dict[str, Verdict] = {"credit_exhausted": "credit", "window_exhausted": "limit"}
    return spent.get(
        exhaustion, "failed"
    )  # refused tool calls are listed in ``denials``; they do not explain a failure that came after them


def _refused(evidence: Evidence | None) -> bool:
    """The CLI's own stop reason says the model declined. The answer's words never count: a model that writes "I refuse" is text."""
    final = evidence.final if evidence and evidence.final else {}
    return bool(evidence and evidence.refusal) or _text(final.get("stop_reason")) in _REFUSALS


def _cache_write(summary: Summary) -> int | None:
    # The pinned any-agent's typed Usage omits cache writes; its accounting record retains them.
    acct = summary.res.get("acct")
    return _whole(acct.get("cache_write")) if isinstance(acct, dict) else None


def _errors(final: Mapping[str, object]) -> str:
    errors = final.get("errors")
    return "; ".join(e for e in errors if isinstance(e, str)) if isinstance(errors, list) and "result" not in final else ""


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _whole(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _context(summary: Summary) -> Context:
    """any-agent 0.42 types this as ``Summary.context``; the pinned 0.40 has only ``res["context_k"]`` (thousands, rounded)."""
    typed: object = getattr(summary, "context", None)
    if typed is not None:
        return Context(*(_whole(getattr(typed, name, None)) for name in ("tokens", "peak_tokens", "window_tokens", "compactions")))
    k = summary.res.get("context_k")
    return Context(tokens=round(k * 1000) if isinstance(k, int | float) and not isinstance(k, bool) else None)


def _reported_cost(summary: Summary) -> float | None:
    return summary.cost


def _opencode_cost(summary: Summary) -> float | None:
    """OpenCode's summary says 0.0 when no step carried a cost; its accounting record says whether the figure is the CLI's own."""
    acct = summary.res.get("acct")
    source = acct.get("cost_source") if isinstance(acct, dict) else None
    if source == "free":
        return summary.cost
    return summary.cost if source == "harness" and summary.cost else None  # 0 from a priced lane = no price known, not free


def _pi_cost(summary: Summary) -> float | None:
    """Pi's summary sums the steps and says 0.0 for none; a cost counts only when a step reported one."""
    steps = summary.res.get("steps")
    for step in steps if isinstance(steps, list) else ():
        usage = step.get("usage") if isinstance(step, dict) else None
        cost = usage.get("cost") if isinstance(usage, dict) else None
        if isinstance(cost, dict) and isinstance(cost.get("total"), int | float) and cost["total"]:
            return summary.cost  # Pi says 0 for a model it has no price for: that is unknown, so only a real figure counts
    return None


def _common(launch: Launch, env: dict[str, str], exe: str) -> LaunchInputs:
    return LaunchInputs(
        exe=exe,
        cwd=str(launch.cwd),
        model=launch.model,
        effort=launch.effort,
        prompt=launch.prompt,
        env=env,
        write=True,
        resume=launch.resume,
    )


def _claude(launch: Launch, place: Place, env: dict[str, str], exe: str) -> LaunchInputs:
    """Direct = Claude's auto mode: its own classifier reviews each call. Sandboxed = the same plus the caller's sandbox settings."""
    if place == "sandbox" and not launch.settings:
        message = "claude cannot run sandbox without settings: pass Claude's sandbox settings JSON, or it would run direct"
        raise ValueError(message)
    return replace(_common(launch, env, exe), settings=launch.settings, budget_usd=launch.budget_usd)


def _codex(launch: Launch, place: Place, env: dict[str, str], exe: str) -> LaunchInputs:
    """Sandboxed = workspace-write with the network off. Direct = no sandbox at all: Codex has no reviewer without one, so direct is
    only for work that cannot run boxed (Unity). Approval is ``never`` in both: nobody is there to answer."""
    access = (
        CodexAccess(sandbox=CodexSandbox.DANGER_FULL_ACCESS, approval=CodexApproval.NEVER)
        if place == "direct"
        else CodexAccess(sandbox=CodexSandbox(launch.codex_sandbox or "workspace-write"), approval=CodexApproval.NEVER, network=False)
    )
    return replace(_common(launch, env, exe), access_policy=access)


def _opencode(launch: Launch, place: Place, env: dict[str, str], exe: str) -> LaunchInputs:  # noqa: ARG001 - sandbox only
    return _common(launch, env, exe)


def _pi(launch: Launch, place: Place, env: dict[str, str], exe: str) -> LaunchInputs:  # noqa: ARG001 - direct only
    return replace(_common(launch, env, exe), access_policy=PiAccess())


ADAPTERS: Mapping[str, Adapter] = {
    a.kind: a
    for a in (
        Adapter(
            kind="claude",
            exe="claude",
            keep=("XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR"),
            places=("direct", "sandbox"),
            harness=lambda env, scratch: CreditsAwareClaude(env=env),  # noqa: ARG005
            inputs=_claude,
            cost=_reported_cost,
        ),
        Adapter(
            kind="codex",
            exe="codex",
            keep=("CODEX_HOME",),
            places=("sandbox", "direct"),
            harness=lambda env, scratch: CodexHarness(env=env),  # noqa: ARG005
            inputs=_codex,
            cost=_reported_cost,
        ),
        Adapter(
            kind="opencode",
            exe="opencode",
            keep=("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"),
            places=("sandbox",),  # any-agent's OpenCode launch always boxes commands (macOS sandbox-exec); it has no direct launch
            harness=lambda env, scratch: OpenCodeHarness(root=scratch, env=env),
            inputs=_opencode,
            cost=_opencode_cost,
        ),
        Adapter(
            kind="pi",
            exe="pi",
            keep=("PI_CODING_AGENT_DIR", "PI_CODING_AGENT_SESSION_DIR"),
            places=("direct",),  # Pi has no sandbox of its own
            harness=lambda env, scratch: PiHarness(env=env),  # noqa: ARG005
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
