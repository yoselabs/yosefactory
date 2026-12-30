from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory import box, usage
from yosefactory.adapters import AgentReport, Launch, adapter
from yosefactory.git_env import for_repo
from yosefactory.place import claude_settings, env_for
from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from any_workflow import Node

__all__ = ["MODEL", "PROMPT", "packet", "parse", "review", "summary"]

PROMPT = Path(__file__).resolve().parents[2] / "workflows" / "prompts" / "advisory-review.md"
MODEL = "sonnet"
RUNS = Path(".yose") / "runs"
_DEFAULT_BRANCHES = ("origin/HEAD", "origin/main", "origin/master", "main", "master")
_VERDICTS = frozenset({"approve", "request_changes"})
_LOUD = frozenset({"blocker", "major"})
_DIFF_CAP = 200_000
_TAIL = 4000

type Verdict = dict[str, object]


def review(node: Node, ctx: Context, *, base: str = "", prompt: Path = PROMPT) -> Outcome:
    model = node.model if node.model and not node.model.startswith("tier:") else MODEL
    try:
        text = packet(prompt.read_text(encoding="utf-8"), node, ctx, repository_diff(ctx.slot, base))
        verdict = _ask(text, node, ctx, model)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        verdict = _unavailable(f"{type(exc).__name__}: {exc}")
    record = {"run": ctx.run, "node": node.id, "model": model, **verdict}
    lines = summary(verdict)[: _TAIL - 500]
    try:
        path = _run_dir(ctx) / f"{node.id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        lines += f"\n(full review: {path})"
    except (OSError, subprocess.SubprocessError) as exc:
        lines += f"\n(review not written: {type(exc).__name__}: {exc})"
    return Outcome(ok=True, output=lines)


def packet(prompt: str, node: Node, ctx: Context, diff: str) -> str:
    parts = [prompt.strip(), f"## Ticket\n{ctx.task}"]
    claims = [(name, text) for name, text in ctx.outputs.items() if name in node.depends_on and text.strip()]
    parts += [f"## Author's claim (output of {name})\n{text[-_TAIL:]}" for name, text in claims]
    if not claims:
        parts.append("## Author's claim\n(none given)")
    cut = "" if len(diff) <= _DIFF_CAP else f"\n(diff cut at {_DIFF_CAP} of {len(diff)} characters; read the rest in the checkout)"
    parts.append(f"## Diff\nThe working folder is the checkout with this change applied.\n\n```diff\n{diff[:_DIFF_CAP]}\n```{cut}")
    return "\n\n".join(parts)


def parse(text: str) -> Verdict:
    decoder = json.JSONDecoder()
    found: Verdict | None = None
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, dict):
            candidate: Verdict = value
            if candidate.get("verdict") in _VERDICTS:
                found = candidate
    if found is None:
        return {**_unavailable("no readable verdict in the reviewer's answer"), "raw": text[-_TAIL:]}
    findings = found.get("findings")
    items: list[object] = findings if isinstance(findings, list) else []
    return {
        "verdict": found["verdict"],
        "summary": str(found.get("summary", "")),
        "findings": [f for f in items if isinstance(f, dict)],
    }


def summary(verdict: Verdict) -> str:
    head = f"review: {verdict['verdict']} (advisory)"
    note = str(verdict.get("summary") or verdict.get("reason") or "")
    lines = [f"{head}: {note}" if note else head]
    findings = verdict.get("findings")
    items: list[object] = findings if isinstance(findings, list) else []
    for item in items:
        if isinstance(item, dict):
            finding: Verdict = item
            if finding.get("severity") in _LOUD:
                what = " ".join(str(finding.get("what", "")).split())
                lines.append(f"- {finding['severity']} {finding.get('file', '?')}:{finding.get('line', '?')} {what}")
    return "\n".join(lines)


def _unavailable(reason: str) -> Verdict:
    return {"verdict": "unavailable", "reason": reason, "findings": []}


def _ledger(ctx: Context) -> Path | None:
    try:
        common = git_command(ctx.slot, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return usage.ledger_path(Path(common).parent, os.environ)


def _ask(text: str, node: Node, ctx: Context, model: str) -> Verdict:
    ledger = _ledger(ctx)
    spend = usage.spent(usage.read(ledger), ctx.run) if ledger is not None else None
    left = None if ctx.budget_usd is None else ctx.budget_usd - (spend.usd if spend else 0.0)
    if left is not None and left <= 0:
        return _unavailable(f"budget: the run's ${ctx.budget_usd:.4f} ceiling is spent, so no review was asked for")
    began = time.time()
    launch = Launch(
        cwd=ctx.slot,
        prompt=text,
        model=model,
        timeout_s=float(node.timeout_s),
        budget_usd=left,
        place="sandbox" if ctx.place.where == "sandbox" or ctx.place.protect else "direct",
        settings=claude_settings(ctx.place),
        read_only=True,
        box=box.policy(ctx.slot, ctx.place, "claude", "claude", os.environ),
    )
    result = adapter("claude").start(launch, os.environ, base=env_for("agent", os.environ))
    if ledger is not None:
        usage.append(ledger, _row(node, ctx, model, result, began))
    if result.state != "done":
        detail = result.detail or result.text
        return _unavailable(f"reviewer run {result.state}: {result.reason} {detail[-500:]}".strip())
    return parse(result.text)


def _row(node: Node, ctx: Context, model: str, result: AgentReport, began: float) -> usage.Row:
    """Record a reviewer launch so the run's budget counts it; it is no quota evidence, so it carries its own license name."""
    return {
        "at": began,
        "seconds": round(time.time() - began, 3),
        "run": ctx.run,
        "node": node.id,
        "attempt": ctx.attempt,
        "license": "review",
        "harness": "claude",
        "model": model,
        "state": result.state,
        "verdict": result.verdict,
        "exhaustion": "none",
        "input": result.usage.input,
        "output": result.usage.output,
        "cost_usd": result.cost_usd,
        "session": result.ref,
    }


def git_command(slot: Path, *args: str, ok: tuple[int, ...] = (0,)) -> str:
    if args and args[0] == "diff":
        args = ("diff", "--no-ext-diff", "--no-textconv", *args[1:])
    done = subprocess.run(("git", *args), cwd=slot, env=for_repo(), check=False, capture_output=True, text=True, errors="replace")
    if done.returncode not in ok:
        raise subprocess.CalledProcessError(done.returncode, done.args, done.stdout, done.stderr)
    return done.stdout


def repository_diff(slot: Path, base: str) -> str:
    start = git_command(slot, "merge-base", base or _default_branch(slot), "HEAD").strip()
    parts = [git_command(slot, "diff", start)]
    new = [name for name in git_command(slot, "ls-files", "--others", "--exclude-standard", "-z").split("\0") if name]
    parts += [git_command(slot, "diff", "--no-index", "--", os.devnull, name, ok=(0, 1)) for name in new]
    return "".join(parts)


def _default_branch(slot: Path) -> str:
    for name in _DEFAULT_BRANCHES:
        if git_command(slot, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", ok=(0, 1)):
            return name
    message = f"no default branch among {', '.join(_DEFAULT_BRANCHES)}; give the review a base"
    raise ValueError(message)


def _run_dir(ctx: Context) -> Path:
    common = git_command(ctx.slot, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return Path(common).parent / RUNS / re.sub(r"[^\w.-]", "_", ctx.run)
