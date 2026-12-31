# Agents: Claude Code, Codex, OpenCode, Pi

The factory runs an agent node through shelf's `any-agent`. `src/yosefactory/adapters.py` adds what the factory decides for
each CLI: the environment the worker gets, where it runs, and one report shape (`AgentReport`) for what it did.
All of it is a proposal until the owner accepts it.

## Which agent runs a node

The routes file decides (`<repo>/.yose/routes.toml`, `src/yosefactory/routing.py`): each license names its `harness`
(`claude`, `codex`, `opencode` or `pi`), and routing picks a license for the node's tier. With no routes file the one license
is Claude Code. A license whose harness the factory does not know fails the node with `no launch: no agent ...`.

## Where each agent runs by default

| Agent | Default | Other | Why |
|---|---|---|---|
| claude | direct | sandbox | Auto mode reviews each call with its own classifier and works headless: a refused call is answered to the model and the run goes on. `sandbox` passes Claude's own sandbox settings. |
| codex | sandbox | direct | `workspace-write`, network off, approval `never`. Codex has no reviewer without a sandbox, so `direct` (`danger-full-access`) is explicit only, when the inner sandbox cannot run (Unity). |
| opencode | sandbox | none | any-agent's launch always wraps the shell tool in macOS `sandbox-exec`; it has no direct launch and does not run on Linux. |
| pi | direct | none | Pi has no sandbox and no permission prompts. The factory boxes the whole process. |

The project's `[run] where` in `yose.toml` sets the place for Claude, OpenCode and Pi. An agent that cannot run in that place
(Pi in `sandbox`, OpenCode in `direct`) is not started: the node fails with `no launch: pi cannot run sandbox ...`. Codex is
the exception: it stays in its own sandbox whatever the project says, unless its license sets
`sandbox = "danger-full-access"`, because a project default of `direct` must not quietly switch Codex's only guard off.

Every factory launch, including the default `Place`, puts the **whole CLI process and its file tools** inside shelf's
`any-sandbox`. There is no opt-out. A host that cannot enforce it fails the node with `no launch: <why>`.
HOME is hidden. The slot, harness login state and temporary files are writable;
the repository's git common directory and required tool installs are reopened read-only. The Git common directory must be outside the slot; an ordinary checkout is refused. Docker sockets, the user's runtime
directory and Linux OrbStack host mounts are hidden, as are the project's additional denied paths.

Review launches (`reviewer`, `advisory`, and `yosefactory.steps:review`) mount the slot and Git state read-only, even for `direct`
projects, with only a freshly recreated `.yose/review/` writable for the verdict; symlinked output folders or an unenforceable box refuse the launch. Claude gets only Bash, Read, Glob and Grep, Codex uses `read-only`, and factory
output and journal writes stay outside the agent process.

Only the launching harness's own login/config entries are reopened. Its executable settings, hooks, plugins, skills,
commands and agent definitions are read-only. History and other projects' transcripts stay hidden. Claude writes its transcript in the
slot's own project folder; Codex launches use a factory home (`~/.local/state/yose/codex`) with the owner's login and settings
linked in, so usage and quota reports survive the launch. A run can read the transcripts of earlier factory runs there. UV and XDG caches use a per-launch temporary directory rather than the owner's cache.
The agent can read **its own model login**. The outer box permits network access for the model API.

The CLI's own sandbox nests inside this boundary. Codex's network-off policy still applies to its tools; its Linux namespace
sandbox and Claude's command sandbox may depend on host support for nested namespaces. If nesting fails, the launch fails;
there is no unboxed fallback. A real Claude and a real Codex launch both ran shell commands inside the box on Linux.
macOS is untried.
Repository commands use `repo_box.run` / `repo_box.command`: every shell node, the gate, install, bootstrap (including
`just --evaluate`), onboarding measurements and Unity Editor launches. There is no workflow
flag or script-path exemption. Enforcement failure fails the step with its reason. Linux is supported; other systems fail
closed until they can enforce the same git metadata pins.

Shell nodes accept `{task}` only as a whole data argument (`"{task}"` or `"--flag={task}"`), never as the program,
inside other text, or as interpreter code after options such as `-c`, `-lc`, `-ec`, `-e`, `--eval` or `--command`.
Unsafe forms fail the node before launch. Pass shell data positionally: `[bash, -c, 'echo "$1"', _, "{task}"]`.
`shape.yaml` passes `"{task}"` whole to `checks/source.sh`.
This keeps task text out of the script; it does not vet what the program that receives the argument does with it.

A shell node written `just check` or `uv run just check` is the gate, with the comparison against the base commit. Any
other command in a `kind: gate` node runs as a plain step; its output says so unless the raw command runs a
`{home}/...` script directly or through `bash`/`sh`.

These commands get no harness login or transcript folders, no tokens and no `SSH_AUTH_SOCK`. HOME, denied paths and host
sockets stay hidden. Installed tools, the workflow folder, adjacent skills and factory Python package/venv are read-only.
The slot and its own git admin directory are writable, along with common objects and the `refs/heads/yose` and corresponding
reflog namespaces. Control files, hooks, info (including object alternates), packed refs and every other ref are pinned read-only after other mounts,
including absent control-file names and ordinary `.git` directories inside a checkout. Missing mount destinations use
factory-created placeholders, removed when the command ends. The factory adds `.yose/` to `info/exclude` before boxing;
`seal.sh` cannot edit that file.

blueprint's coverage cache in the shared git dir is replaced by a folder of the factory's own, and gate receipts stay
read-only, so nothing a step writes decides what the owner's gate skips.

The repository's issue tracker (`.beads` of the main checkout) is mounted as a copy that is thrown away: a gate can lint it,
and nothing a step writes reaches it.

Temporary files use a private tmpfs, never writable host `/tmp`. Caches persist under `~/.local/state/yose/cache`
(`UV_LINK_MODE=copy`), while `GATE_LEASE_ROOT` uses the account's existing gate lease namespace. Git author/committer identity
is read outside the box. Onboarding additionally opens its probe output for writing and its probe plugin for reading;
Unity opens its requested log/evidence directories. These are the only extra write grants.

Publishing is `yosefactory.steps:publish <workflow> <base> [no-gate]`. It checks journaled commit receipts, ancestry, the
reproduction digest, HEAD and clean-tree state. The report is bounded regular plain data, opened without following either
the `.yose` directory or `pr.md` symlinks. A clean temporary bare repository pushes exactly the verified object to
`refs/heads/yose/<run>` without force. The remote URL comes from the main git config with includes disabled; slot hooks,
SSH commands, URL rewrites, global git config and replacement objects do not participate. HTTPS authentication uses only
the factory-selected `gh auth git-credential` helper. `gh` runs outside the slot with an explicit repository and a factory
body file, finding the existing draft on retries. Failure output never repeats subprocess output or credential-bearing URLs.
Publishing keeps the node's overall time limit and always opens a draft.

After workflow execution, the coordinator hands successful gated publications to the lander. Landing ships off: no policy,
or a disabled policy on the target branch, leaves the draft and makes exactly the existing publication GitHub calls.
The coordinator uses `<repo>/.yose/landing`, a separate clone with independent objects, outside every run slot. It checks
that clone's origin and existing own-clone guard before use. Agents cannot write it. The lander reads policy again from
the fetched target, applies owner holds and checks reviews before marking a draft ready. The run's `landing` result says
`landed`, `off`, or `held`, with reasons or detail. Publication remains successful when landing is held or fails.

Run landing fast-forwards to the exact commit in the publication's verified receipt. A diverged target is held; no rebase
or new merge commit substitutes for that head. The landing gate executes the change through `verify` and `repo_box`.
A saved handoff result is reused on resume. If delivery succeeded before that result was saved, target ancestry lets the
lander recognize delivery without another gate, ready call or push. An off or held result remains recorded, except a failure that may have come after delivery (network, lease, git error): that
is reported as held and not saved, so a resume checks target ancestry again. Manual `yose land pr` and batch retain their
checked merge behavior. `land undo` takes a merge commit it recognized, or the head of a run landing that the landing clone's
`land.jsonl` records with the target tip it was delivered onto; it reverts that whole range as one new commit through the
usual holds, gate and delivery. A landing recovered from ancestry has no recorded base and is not undone by the tool.

Before enabling landing, the owner must configure the GitHub ruleset to protect the target and authorize only the landing
deploy key to bypass it, authenticate `gh` for PR/review/status operations and publication, and set `YOSE_LAND_SSH_KEY` in
the coordinator's environment to that key's path. Keep the key outside slots and tool installations; overlapping paths
fail closed. Worker environments never receive the variable, and both sandbox policies hide its path. Publication and
GitHub subprocesses also drop the variable. The host must support the repository sandbox, Git identity and SSH host trust,
and the dedicated clone must be able to prepare and execute the project's gate. Only the owner changes target-branch
landing policy; this change enables no repository.

Unboxed operations remain: hardened Git metadata/status/diff and checkout administration; installed `gh` API queries and
factory publishing; installed `ps`, copy and system probes; and isolated Python (`-I`) launches of the factory itself.
They administer the factory or read data rather than invoke project recipes. Git calls run no hook and no fsmonitor, also
for nested repositories, and do not look inside a submodule's worktree. Review diffs disable external diff drivers and text
conversion. Filters and signing still come from the owner's own git config; a box cannot write the repository's. Test-only fakes are test harnesses. Listing recipes (`just --summary`, which evaluates nothing) and the hand-run Unity
confirmation script on the owner's own project are not boxed either.

Residual boundaries: network is enabled, including localhost, and host sockets outside the masked paths remain reachable; repository code can contact services that authenticate
without a token. Shared object storage, caches, gate leases and all `yose/*` refs are intentionally writable, so a hostile
command can damage or block other runs through those shared grants. Git object files remain attacker-controlled input to
unboxed Git parsers; existing external object alternates and symlinks are not a separate object-store isolation boundary. An ordinary checkout uses a disposable writable git admin view: only HEAD, index and HEAD's reflog are copied back
(with concurrent-change detection), alongside the explicitly shared object/ref/log/receipt paths. Temporary absent-name pins
assume a checkout is used by one factory launch at a time; an abrupt factory kill can leave harmless empty placeholders.
The host's installed tools, factory package, main repository transport configuration and operating-system sandbox remain
trusted. This does not isolate CPU, memory or disk exhaustion. Live GitHub authentication and a real licensed Unity Editor
are not covered by the local fake-service tests.

A refused tool call does not set the verdict: it is listed in `denials`, and the run may still finish.

The worker's environment is the project's allow-list for agents (`place.ROLES["agent"]`) plus the CLI's own folders
(`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `PI_CODING_AGENT_DIR`, XDG folders for OpenCode). No API key of the factory's own
process reaches a worker. OpenCode and Pi therefore need their key named in the adapter before they can run for real;
that is on purpose (keys only, never a subscription sign-in).

## Verdicts

Every launch ends as one of these. A node that did not finish leads its output with the word, and the word is in the
report line.

| Verdict | What happened | What the runner should do |
|---|---|---|
| `ok` | the agent finished | go on |
| `refused` | the model declined the request (the CLI's own stop reason, never the answer's words) | do not retry as is: another agent, or the owner |
| `denied` | the run was stopped for touching a secret path | do not retry: the place or its rules must change |
| `limit` | throttled; `exhausted` when a quota window is proven spent, `resets_at` when the CLI says when it opens | wait until the reset, or switch agent |
| `credit` | no balance, or the account's spend cap is reached | switch agent; ask the owner |
| `budget` | the cap this launch was given (`budget_usd`) was reached | stop and ask the owner |
| `login` | not signed in, key missing or wrong | stop and ask the owner |
| `timeout` | the deadline or the watchdog stopped a silent run | retry the same agent once |
| `stopped` | the factory asked it to stop | nothing |
| `failed` | anything else | retry the same agent, then switch |

The runner does not act on verdicts yet: it retries by the workflow's own rules. Switching agents and waiting for a reset
are not built.

## The usage ledger

Every agent launch is one row of `<repo>/.yose/usage.jsonl` (`src/yosefactory/usage.py`). Beside what routing needs
(license, exhaustion, reset time) a row now carries, in the same shape for every agent: `verdict`, tokens (input, cached,
output, reasoning, requests), `cost_usd` (null when the CLI gave none or has no price for the model, never 0 for unknown),
`context_tokens`, `context_peak`, `context_window`, `compactions`, refused tool calls (`denials`), the `session` to resume,
the model that answered and the CLI version.

## The behaviour tests

`tests/conformance/test_adapters.py` holds one set of assertions; it runs against a fake of each CLI in
`tests/conformance/fakes/`. `tests/conformance/test_routed.py` runs the same fakes through the factory's own executor. A fake prints the real stream shapes for a named scenario and records how it was called.

    uv run pytest tests/conformance -n 4

Three kinds of result:

- pass: the adapter shows the behaviour.
- skip, reason "CLI gives no signal: ...": the CLI itself says nothing a program could read (Codex and a refusal in
  prose; Pi and quota). Nothing to fix in an adapter; the factory has to judge another way.
- strict xfail, reason names the gap: the CLI gives the signal and any-agent drops it. When shelf closes the gap the
  test turns red; delete its line in `GAPS`.

To check the fakes against a newer any-agent without moving the pin:

    PYTHONPATH=<shelf>/packages/any-agent/src uv run pytest tests/conformance -n 4

## Adding a fifth agent

1. any-agent needs a harness for it (shelf).
2. Write `tests/conformance/fakes/<kind>.py`: `SCENARIOS` (answer, nocost, denied, limit, credit, login, refusal,
   softfail, crash; budget and spendcap where the CLI has them), `VERSION`, `BEFORE`. Take shapes from the CLI's source
   or docs and say in the docstring where each came from.
3. Add an `Adapter` to `ADAPTERS`: executable, environment allow-list, places, launch inputs, cost reader.
4. Add its entries to `WRITE`, `RESUME` and `COST` in the test module, and to `SILENT` or `GAPS` for what it cannot show.
5. Run the suite. Do not loosen an assertion for one agent.

## Known gaps (2026-12-31)

Research with sources, per CLI: `/mnt/project-files/agents/claude.md`, `codex.md`, `opencode.md`, `pi.md`.
The gaps these tests prove: `/mnt/project-files/agents/gaps-from-tests.md`.

- Pi context window is not read (yosefactory-kve).
- Refusals: read for Claude by the factory (from the result's `stop_reason`); dropped by any-agent for OpenCode and Pi;
  Codex gives no signal.
- Codex: a spent window is proven but its reset time is lost; spend-cap wordings are not credit.
- Pi: a missing key is not `login`; compaction is not counted; the window is not read.
- OpenCode: any-agent speaks the 1.x line only; 2.x (`@opencode/cli`) has other flags and event shapes.
- A stop the factory asks for goes through any-agent's lane check, looked at every 10 seconds.
- Resume: `Launch.resume` and `AgentReport.ref` work for all four.

## Spending and sign-in rules

- `budget_usd` is a ceiling for the whole run, retries included. Each claude launch gets what is left (`--max-budget-usd`); once the ledger shows the ceiling spent, the node stops with `budget:` and no retry. A launch that reported no cost is named in that message and never counted as zero. With no budget given, the workflow file's own `defaults.budget_usd` applies if it sets one; otherwise there is no cap. Codex has no native cap: its launches are only counted afterwards, and only if they report a cost.
- A node that pins a model waits for that license's closed window like any other node. A success that began before a limit hit does not reopen the license.
- `yose run` refuses before the first paid step when a node asks for a tier no license offers.
- A claude launch is named before it starts (`--session-id`, a stable id of run, node and attempt). A retry or a wake resumes the node's last claude session with only the failure text; if the session is gone, it starts fresh.
- A license may set `auth = "api_key"` (claude only, needs `credits = true` because every token bills) and `api_key_env`. The key is read from the factory's environment and given to the launching agent alone; check, install and tool steps never see it.
- Workers get a fixed claude tool list: Read, Glob, Grep, Bash, plus Edit and Write unless read-only; no web, no sub-agents, no MCP.
