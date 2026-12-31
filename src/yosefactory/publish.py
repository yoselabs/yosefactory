from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn
from urllib.parse import SplitResult, urlsplit

import git_porcelain
from any_lease import LeaseTimeoutError
from any_pipeline import Entry, Journal, fingerprint

from yosefactory import flow, proc
from yosefactory.git_env import for_repo
from yosefactory.github import GitHubError
from yosefactory.land import GateRun, Lander, Landing
from yosefactory.land_guard import run_clone
from yosefactory.land_policy import POLICY_PATH, PolicyError, parse
from yosefactory.lowering import report
from yosefactory.runner import Outcome
from yosefactory.verify import VerifyError, VerifyOptions, failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from any_workflow import Node, Plan

    from yosefactory.runner import Context, RunResult

_GH_ENVIRONMENT_KEYS = ("GH_REPO", "GH_HOST", "YOSE_LAND_SSH_KEY")
_SPACE_CODEPOINT = 32
_PR_NOT_FOUND_CODES = (2, 3)
_PR_NOT_FOUND = 3
_PUBLISH_WORDS = 3

_LIMIT = 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


class PublishError(Exception):
    pass


def _refuse(reason: str) -> NoReturn:
    raise PublishError(reason)


def _data(parent: Path, name: str) -> str:
    directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                _refuse(f"{name} must be a regular file")
            data = stream.read(_LIMIT + 1)
            if len(data) > _LIMIT:
                _refuse(f"{name} is too large")
            return data.decode("utf-8")
    finally:
        os.close(directory)


def _ambient() -> dict[str, str]:
    env = for_repo({k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in _GH_ENVIRONMENT_KEYS})
    env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    return env


def _program(name: str, slot: Path) -> str:
    path = shutil.which(name)
    if path is None or any(p.is_relative_to(slot.resolve()) for p in (Path(path).resolve(), Path(path).parent.resolve())):
        _refuse(f"no trusted {name} executable")
    return str(Path(path).absolute())


@dataclass(frozen=True)
class _Commands:
    git: str
    env: dict[str, str]
    until: float
    slot: Path

    def run(self, cwd: Path, argv: tuple[str, ...]) -> tuple[int | None, str]:
        left = self.until - time.monotonic()
        if left <= 0:
            _refuse("publication time limit reached")
        return proc.run(argv, cwd, env=self.env, timeout=left, slot=self.slot)

    def read(self, cwd: Path, *args: str) -> str:
        code, output = self.run(cwd, (self.git, *args))
        if code != 0:
            _refuse("publication git operation failed or timed out")
        return output.strip()


@dataclass(frozen=True)
class _Inputs:
    common: Path
    gitdir: Path
    report: str
    receipts: dict[str, str]
    repro_text: str
    lowered: str = ""


def _lowered(slot: Path, git: _Commands, receipts: dict[str, str]) -> str:
    def at(commit: str) -> Callable[[str], bytes | None]:
        def read(name: str) -> bytes | None:
            if not git.read(slot, "ls-tree", "-r", commit, "--", name):
                return None
            code, text = git.run(slot, (git.git, "show", f"{commit}:{name}"))
            return text.encode() if code == 0 else None

        return read

    old, new = at(receipts["base"]), at(receipts["verified"])

    def edits(path: str) -> tuple[int, int] | None:
        line = git.read(slot, "diff", "--numstat", "--no-renames", receipts["base"], receipts["verified"], "--", path)
        parts = line.split("\t")
        return (int(parts[0]), int(parts[1])) if len(parts) > 1 and parts[0].isdigit() and parts[1].isdigit() else None

    return report.section(lambda name: (old(name), new(name)), edits)


def _inputs(ctx: Context, git: _Commands) -> _Inputs:
    common = Path(git.read(ctx.slot, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    gitdir = Path(git.read(ctx.slot, "rev-parse", "--absolute-git-dir"))
    report = _data(ctx.slot / ".yose", "pr.md")
    if not report.splitlines() or not report.splitlines()[0].strip():
        _refuse("pr.md has no title")
    receipts: dict[str, str] = {}
    for name in ("base", "verified", "repro"):
        value = ctx.receipts.get(name)
        if value is None and name == "repro":
            continue
        if not value or not _SHA.fullmatch(value):
            _refuse("invalid commit receipt")
        receipts[name] = value
    if git.read(ctx.slot, "rev-parse", "HEAD") != receipts["verified"]:
        _refuse("HEAD is not verified")
    if git.read(ctx.slot, "status", "--porcelain", "--untracked-files=all"):
        _refuse("tree changed after verification")
    repro_text = ""
    if "repro" in receipts:
        repro_text = _data(gitdir / "yose", "repro.txt")
        if hashlib.sha256(repro_text.encode()).hexdigest() != ctx.receipts.get("repro.txt"):
            _refuse("repro.txt changed")

    lowered = _lowered(ctx.slot, git, receipts)
    return _Inputs(common, gitdir, report, receipts, repro_text, lowered)


def _remote(common: Path, cwd: Path, git: _Commands) -> str:
    url = git.read(cwd, "config", "--no-includes", "--file", str(common / "config"), "--get", "remote.origin.url")
    parsed = urlsplit(url)
    if _unsafe_url_prefix(url) or _unsupported_scheme(parsed.scheme) or _unsafe_url_options(parsed):
        _refuse("origin URL is not a supported credential-free transport")
    if not parsed.scheme and not (Path(url).is_absolute() or re.fullmatch(r"[\w.-]+@[\w.-]+:[\w./-]+", url)):
        _refuse("origin URL must be absolute or an SSH repository")
    return url


def _repo_arg(remote: str) -> str:
    parsed = urlsplit(remote)
    if parsed.scheme in {"https", "ssh"}:
        return f"{parsed.hostname}/{parsed.path.lstrip('/').removesuffix('.git')}"
    if match := re.fullmatch(r"[\w.-]+@([\w.-]+):([\w./-]+)", remote):
        return f"{match[1]}/{match[2].removesuffix('.git')}"
    return remote


def _push(root: Path, data: _Inputs, branch: str, gh: str, git: _Commands) -> str:
    remote = _remote(data.common, root, git)
    bare = root / "publish.git"
    algorithm = git.read(git.slot, "rev-parse", "--show-object-format")
    if algorithm not in {"sha1", "sha256"}:
        _refuse("unsupported git object format")
    git.read(root, "init", "-q", "--bare", f"--object-format={algorithm}", str(bare))
    (bare / "objects/info/alternates").write_text(str(data.common / "objects") + "\n")
    verified = data.receipts["verified"]
    for value in data.receipts.values():
        if git.read(bare, "cat-file", "-t", value) != "commit":
            _refuse("receipt is not a commit")
        git.read(bare, "merge-base", "--is-ancestor", value, verified)
    if "repro" in data.receipts:
        git.read(bare, "merge-base", "--is-ancestor", data.receipts["base"], data.receipts["repro"])
    helper = f"credential.helper=!{shlex.quote(gh)} auth git-credential"
    git.read(
        bare,
        "-c",
        "credential.helper=",
        "-c",
        helper,
        "-c",
        "protocol.allow=never",
        "-c",
        "protocol.file.allow=always",
        "-c",
        "protocol.https.allow=always",
        "-c",
        "protocol.ssh.allow=always",
        "push",
        "-q",
        remote,
        f"{verified}:refs/heads/{branch}",
    )
    return remote


def _body(data: _Inputs, run: str, workflow: str, *, no_gate: bool) -> str:
    body = "".join(data.report.splitlines(keepends=True)[1:])
    body += f"\n## Receipts\n\n| what | commit |\n|---|---|\n| base | {data.receipts['base']} |\n"
    if "repro" in data.receipts:
        body += f"| failing test committed (red) | {data.receipts['repro']} |\n"
    body += f"| checked and green | {data.receipts['verified']} |\n"
    if "repro" in data.receipts:
        body += f"\nRed before the fix, green after: `{' '.join(data.repro_text.splitlines())}`\n"
    body += f"\n{data.lowered}" if data.lowered else ""
    body += f"\nMade by `yose run {run}`, workflow `{workflow}`."
    return body + (" No code changed, so the gate was not run.\n" if no_gate else " The gate (`just check`) passed on the last commit.\n")


def publish(node: Node, ctx: Context) -> Outcome:

    started = time.monotonic()
    try:
        outcome = _publish(node, ctx)
    except PublishError as exc:
        outcome = Outcome(ok=False, output=f"publish refused: {exc}")
    except (OSError, UnicodeError, ValueError):
        outcome = Outcome(ok=False, output="publish refused: unsafe or unreadable publication data")
    if ctx.events:
        ctx.events.write(
            "tool",
            node=node.id,
            attempt=ctx.attempt,
            id=f"{node.id}-{ctx.attempt}",
            text="publish",
            done=True,
            ok=outcome.ok,
            exit=0 if outcome.ok else 1,
            ms=round((time.monotonic() - started) * 1000),
            out=outcome.output,
        )
    return outcome


def _publish(node: Node, ctx: Context) -> Outcome:
    if len(node.argv) not in _PR_NOT_FOUND_CODES or (len(node.argv) == _PR_NOT_FOUND and node.argv[2] != "no-gate"):
        _refuse("publish expects workflow, base branch, optional no-gate")
    workflow, into = node.argv[:2]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", ctx.run) or ".." in ctx.run or into.startswith("-") or not into:
        _refuse("invalid branch")
    branch = f"yose/{ctx.run}"
    git = _Commands(_program("git", ctx.slot), for_repo(_ambient()), time.monotonic() + node.timeout_s, ctx.slot)
    gh = _program("gh", ctx.slot)
    data = _inputs(ctx, git)
    with tempfile.TemporaryDirectory(prefix="yose-publish-") as temporary:
        root = Path(temporary)
        remote = _push(root, data, branch, gh, git)
        repo = _repo_arg(remote)
        code, url = git.run(root, (gh, "pr", "view", branch, "--json", "url", "--jq", ".url", "--repo", repo))
        if code == 0 and url.strip():
            return _published(data.gitdir, url.strip())
        if code is None:
            _refuse("publication time limit reached")
        title = re.sub(r"^#+ *", "", data.report.splitlines()[0])[:72]
        body_file = root / "body.md"
        body_file.write_text(_body(data, ctx.run, workflow, no_gate=len(node.argv) == _PR_NOT_FOUND))
        code, url = git.run(
            root,
            (
                gh,
                "pr",
                "create",
                "--draft",
                "--base",
                into,
                "--head",
                branch,
                "--title",
                title,
                "--body-file",
                str(body_file),
                "--repo",
                repo,
            ),
        )
        if code != 0:
            _refuse("could not create draft PR or publication timed out")
        return _published(data.gitdir, url.strip())


def _published(gitdir: Path, url: str) -> Outcome:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or any(ord(c) < _SPACE_CODEPOINT for c in url):
        _refuse("gh returned an invalid PR URL")
    folder = gitdir / "yose"
    folder.mkdir(exist_ok=True)
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open("ledger.tsv", os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        with os.fdopen(fd, "w") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                _refuse("ledger must be a regular file")
            stream.write(f"publish\tpass\t{url}\n")
    finally:
        os.close(directory)
    return Outcome(ok=True, output=url)


def _unsafe_url_prefix(url: str) -> bool:
    return not url or url.startswith("-") or any(ord(c) < _SPACE_CODEPOINT for c in url) or "::" in url


def _unsupported_scheme(scheme: str) -> str | bool:
    return scheme and scheme not in {"https", "ssh", "file"}


def _unsafe_url_options(parsed: SplitResult) -> str | bool | None:
    return parsed.query or parsed.fragment or parsed.password or (parsed.scheme == "https" and parsed.username)


def landing_result(root: Path, plan: Plan, result: RunResult, run: str, make: Callable[[str], Lander]) -> dict[str, object]:
    publishes = [
        step.node
        for step in plan.steps
        if step.node.exec == "python" and step.node.call.startswith("yosefactory.steps:publish ") and step.node.id in result.outputs
    ]
    if not publishes:
        return {}
    node = publishes[-1]
    url = result.outputs[node.id].strip()
    before = {step.node.id for step in plan.steps[: next(i for i, step in enumerate(plan.steps) if step.node.id == node.id)]}
    head = flow.receipts(plan, {name: out for name, out in result.outputs.items() if name in before}).get("verified", "")
    try:
        done = _land_published(root, node, (result, head), run, make)
    except (
        OSError,
        ValueError,
        RuntimeError,
        GitHubError,
        PolicyError,
        git_porcelain.GitError,
        subprocess.SubprocessError,
        LeaseTimeoutError,
    ) as exc:
        done = Landing(
            "held", url, head, detail=f"landing failed ({type(exc).__name__}); the change may already be delivered, a resume checks"
        )
        return {**asdict(done), "reasons": list(done.reasons), "transient": True}
    return {**asdict(done), "reasons": list(done.reasons)}


def _land_published(root: Path, node: Node, published: tuple[RunResult, str], run: str, make: Callable[[str], Lander]) -> Landing:
    result, head = published
    url = result.outputs[node.id].strip()
    words = node.call.split()
    if len(words) < _PUBLISH_WORDS:
        return Landing("held", url, head, detail="the publish step names no target branch")
    target = words[2]
    env = _ambient()
    repo = git_porcelain.RealRepo(root, ambient={**env, **git_porcelain.hardened_env(env)})
    policy = parse(repo.read_regular(repo.commit(f"refs/remotes/origin/{target}"), POLICY_PATH))
    if not policy.enabled:
        return Landing("off", url, detail=f"no enabled {POLICY_PATH} on {target}")
    if result.state != "done" or len(words) != _PUBLISH_WORDS or not _SHA.fullmatch(head):
        return Landing("held", url, head, detail="the run did not finish with a gated publication")
    number = int(urlsplit(url).path.rstrip("/").split("/")[-1])
    clone = run_clone(root, os.environ)
    done = make(str(clone)).land_run(number, head, f"yose/{run}")
    return (
        done
        if done.state in {"landed", "off", "held"}
        else Landing("held", url, head, reasons=done.reasons, detail=done.detail or done.state)
    )


@dataclass(frozen=True, kw_only=True)
class RunLanding:
    root: Path
    plan: Plan
    run: str
    journal: Journal
    guard: Callable[[], None]
    make: Callable[[str], Lander]
    land: Callable[[Path, Plan, RunResult, str, Callable[[str], Lander]], dict[str, object]] = landing_result

    async def finish(self, result: RunResult) -> dict[str, object]:
        fp = fingerprint("__landing__", "", self.run)
        previous = next((entry.value for entry in await self.journal.read(self.run) if entry.fingerprint == fp), None)
        if previous is not None:
            found: dict[str, object] = json.loads(previous)
            return found
        self.guard()
        done = await asyncio.to_thread(self.land, self.root, self.plan, result, self.run, self.make)
        if done and not done.get("transient"):
            await self.journal.append(Entry(self.run, fp, json.dumps(done), time.time()), guard=self.guard)
        return done


def landing_gate(checkout: Path) -> GateRun:
    try:
        result = verify(checkout, VerifyOptions())
    except VerifyError as exc:
        return GateRun(ok=False, report=str(exc))
    return GateRun(ok=result.ok, report="" if result.ok else failure_report(result))


def landing_environment(ambient: Mapping[str, str]) -> dict[str, str]:
    env = dict(ambient)
    key = env.get("YOSE_LAND_SSH_KEY", "")
    if key:
        env["GIT_SSH_COMMAND"] = f"ssh -i {shlex.quote(key)} -o IdentitiesOnly=yes -o IdentityAgent=none"
        env |= git_porcelain.appended_config(env, [("url.git@github.com:.pushInsteadOf", "https://github.com/")])
    return env
