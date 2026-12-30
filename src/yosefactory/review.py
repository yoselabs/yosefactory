"""The advisory review step: one read-only Claude run reads the change after the gate and leaves a verdict for the person who merges.

The node is ok whatever the review says. A reviewer that fails, times out or answers with no readable verdict is recorded as
``unavailable``, never as an approval. The prompt is ``workflows/prompts/advisory-review.md`` of this checkout, read at each run.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from any_agent import ClaudeHarness, LaunchInputs, RunOutcome, finish_attempt, run

from yosefactory.git_env import for_repo
from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from any_workflow import Node

__all__ = ["MODEL", "PROMPT", "packet", "parse", "review", "summary"]

PROMPT = Path(__file__).resolve().parents[2] / "workflows" / "prompts" / "advisory-review.md"
MODEL = "sonnet"
RUNS = Path(".yose") / "runs"
_KEEP = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK", "XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR")
_DEFAULT_BRANCHES = ("origin/HEAD", "origin/main", "origin/master", "main", "master")
_VERDICTS = frozenset({"approve", "request_changes"})
_LOUD = frozenset({"blocker", "major"})
_DIFF_CAP = 200_000
_TAIL = 4000

type Verdict = dict[str, object]


def review(node: Node, ctx: Context, *, base: str = "", prompt: Path = PROMPT) -> Outcome:
    """Review the slot's change against ``base`` (default: where it left the default branch), write the verdict, always ok."""
    model = node.model if node.model and not node.model.startswith("tier:") else MODEL
    try:
        text = packet(prompt.read_text(encoding="utf-8"), node, ctx, _diff(ctx.slot, base))
        verdict = _ask(text, ctx, model, float(node.timeout_s))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        verdict = _unavailable(f"{type(exc).__name__}: {exc}")
    record = {"run": ctx.run, "node": node.id, "model": model, **verdict}
    lines = summary(verdict)[: _TAIL - 500]  # the verdict leads, so a long list loses its end
    try:
        path = _run_dir(ctx) / f"{node.id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        lines += f"\n(full review: {path})"
    except (OSError, subprocess.SubprocessError) as exc:
        lines += f"\n(review not written: {type(exc).__name__}: {exc})"
    return Outcome(ok=True, output=lines)


def packet(prompt: str, node: Node, ctx: Context, diff: str) -> str:
    """What the reviewer reads: the prompt, the ticket, what the nodes it depends on said, and the diff."""
    parts = [prompt.strip(), f"## Ticket\n{ctx.task}"]
    claims = [(name, text) for name, text in ctx.outputs.items() if name in node.depends_on and text.strip()]
    parts += [f"## Author's claim (output of {name})\n{text[-_TAIL:]}" for name, text in claims]
    if not claims:
        parts.append("## Author's claim\n(none given)")
    cut = "" if len(diff) <= _DIFF_CAP else f"\n(diff cut at {_DIFF_CAP} of {len(diff)} characters; read the rest in the checkout)"
    parts.append(f"## Diff\nThe working folder is the checkout with this change applied.\n\n```diff\n{diff[:_DIFF_CAP]}\n```{cut}")
    return "\n\n".join(parts)


def parse(text: str) -> Verdict:
    """The last JSON object in ``text`` that carries a known verdict, whatever surrounds it; ``unavailable`` when there is none."""
    decoder = json.JSONDecoder()
    found: Verdict | None = None
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("verdict") in _VERDICTS:
            found = value
    if found is None:
        return {**_unavailable("no readable verdict in the reviewer's answer"), "raw": text[-_TAIL:]}
    findings = found.get("findings")
    return {
        "verdict": found["verdict"],
        "summary": str(found.get("summary", "")),
        "findings": [f for f in findings if isinstance(f, dict)] if isinstance(findings, list) else [],
    }


def summary(verdict: Verdict) -> str:
    """The node's output: the verdict, its summary or the reason there is none, and one line per blocker or major finding."""
    head = f"review: {verdict['verdict']} (advisory)"
    note = str(verdict.get("summary") or verdict.get("reason") or "")
    lines = [f"{head}: {note}" if note else head]
    findings = verdict.get("findings")
    for item in findings if isinstance(findings, list) else []:
        if isinstance(item, dict) and item.get("severity") in _LOUD:
            what = " ".join(str(item.get("what", "")).split())
            lines.append(f"- {item['severity']} {item.get('file', '?')}:{item.get('line', '?')} {what}")
    return "\n".join(lines)


def _unavailable(reason: str) -> Verdict:
    return {"verdict": "unavailable", "reason": reason, "findings": []}


def _ask(text: str, ctx: Context, model: str, timeout_s: float) -> Verdict:
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    harness = ClaudeHarness(env=env)
    inputs = LaunchInputs(
        exe="claude", cwd=str(ctx.slot), model=model, effort="", prompt=text, env=env, write=False, budget_usd=ctx.budget_usd
    )

    def execute() -> RunOutcome:
        return run(harness, harness.launch_spec(inputs), timeout_s)

    result = finish_attempt(harness, execute, env)
    if result.outcome.state != "done":
        detail = result.outcome.detail or result.summary.text
        return _unavailable(f"reviewer run {result.outcome.state}: {result.outcome.reason} {detail[-500:]}".strip())
    return parse(result.summary.text)


def _git(slot: Path, *args: str, ok: tuple[int, ...] = (0,)) -> str:
    if args and args[0] == "diff":
        args = ("diff", "--no-ext-diff", "--no-textconv", *args[1:])
    done = subprocess.run(("git", *args), cwd=slot, env=for_repo(), check=False, capture_output=True, text=True, errors="replace")
    if done.returncode not in ok:
        raise subprocess.CalledProcessError(done.returncode, done.args, done.stdout, done.stderr)
    return done.stdout


def _diff(slot: Path, base: str) -> str:
    """Everything the slot holds beyond ``base``: commits, uncommitted edits and new files git does not track yet."""
    start = _git(slot, "merge-base", base or _default_branch(slot), "HEAD").strip()
    parts = [_git(slot, "diff", start)]
    new = [name for name in _git(slot, "ls-files", "--others", "--exclude-standard", "-z").split("\0") if name]
    parts += [_git(slot, "diff", "--no-index", "--", os.devnull, name, ok=(0, 1)) for name in new]  # 1 is "they differ"
    return "".join(parts)


def _default_branch(slot: Path) -> str:
    for name in _DEFAULT_BRANCHES:
        if _git(slot, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", ok=(0, 1)):
            return name
    message = f"no default branch among {', '.join(_DEFAULT_BRANCHES)}; give the review a base"
    raise ValueError(message)


def _run_dir(ctx: Context) -> Path:
    """``<repo>/.yose/runs/<run>``, beside the journal: outside the slot's tree, so the review is never committed with the change."""
    common = _git(ctx.slot, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return Path(common).parent / RUNS / re.sub(r"[^\w.-]", "_", ctx.run)
