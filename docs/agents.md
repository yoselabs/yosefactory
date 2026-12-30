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

Only the launching harness's own login/config entries are reopened. Its executable settings, hooks, plugins, skills,
commands and agent definitions are read-only. History and other projects' transcripts stay hidden. Claude writes its transcript in the
slot's own project folder; Codex launches use a factory home (`~/.local/state/yose/codex`) with the owner's login and settings
linked in, so usage and quota reports survive the launch. A run can read the transcripts of earlier factory runs there. UV and XDG caches use a per-launch temporary directory rather than the owner's cache.
The agent can read **its own model login**. The outer box permits network access for the model API.

The CLI's own sandbox nests inside this boundary. Codex's network-off policy still applies to its tools; its Linux namespace
sandbox and Claude's command sandbox may depend on host support for nested namespaces. If nesting fails, the launch fails;
there is no unboxed fallback. A real Claude and a real Codex launch both ran shell commands inside the box on Linux.
macOS is untried.
Gate, tool and install steps are **not boxed**.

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

## Known gaps (2026-12-27)

Research with sources, per CLI: `/mnt/project-files/agents/claude.md`, `codex.md`, `opencode.md`, `pi.md`.
The gaps these tests prove: `/mnt/project-files/agents/gaps-from-tests.md`.

- The pinned any-agent (0.40.0) has no context window and no compaction count; 0.42.0 has both for Claude and Codex.
- Refusals: read for Claude by the factory (from the result's `stop_reason`); dropped by any-agent for OpenCode and Pi;
  Codex gives no signal.
- Codex: a spent window is proven but its reset time is lost; spend-cap wordings are not credit.
- Pi: a missing key is not `login`; compaction is not counted; the window is not read.
- OpenCode: any-agent speaks the 1.x line only; 2.x (`@opencode/cli`) has other flags and event shapes.
- A stop the factory asks for goes through any-agent's lane check, looked at every 10 seconds.
- Resume: `Launch.resume` and `AgentReport.ref` work for all four; the runner does not pass a ref yet.
