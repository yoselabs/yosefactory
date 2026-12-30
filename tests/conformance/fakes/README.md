# Test context

Fixture intent retained from the upgrade; assessment descriptions describe the original findings.

## claude.py

- **Overview**: A fake ``claude -p --output-format stream-json --verbose``: the message shapes of Claude Code 2.1.358, no model.  Shapes follow the published SDK types (``sdk.d.ts`` 0.3.358: SDKSystemMessage, SDKResultSuccess, SDKResultError, SDKRateLimitEvent, SDKCompactBoundaryMessage); no full captured line is published. Two things a reader must know: an API failure (sign-in, limit, 5xx) ends as ``subtype: "success"`` with ``is_error: true`` and ``api_error_status``, and an error subtype carries ``errors`` and no ``result`` string. The usage-limit and credit wordings are not documented; they are the words any-agent's ladder knows.
- **result**: An SDKResultSuccess, or with ``text=None`` an SDKResultError (no ``result`` key; the caller passes ``errors``).
- **api_failure**: How an API failure ends a run: a synthetic assistant message with the typed ``error``, then a "success" that is an error.
- Line 174: the stream says the model call failed and the process still exits 0: the exit code must never decide alone

## cli.py

- **Overview**: What every fake agent CLI shares: read the scenario beside the script, record how it was called, print the stream, exit.  A scenario is ``(lines, stderr, exit code)``. ``hang`` and ``stop`` print the first line, start a child and wait to be killed. ``before`` lets a fake leave what its CLI leaves beside the stream (Codex writes a rollout file).
- Line 31: opencode's transcript export after a run: not a launch, and it never waits
- Line 43: a grandchild the stop must take along

## codex.py

- **Overview**: A fake ``codex exec --json``: the event shapes of Codex CLI 0.180.0, no model.  ``--json`` carries the thread, items and one usage record per turn. Per-request tokens, the context window, quota windows and compaction are only in the rollout file under ``$CODEX_HOME/sessions``, so the fake writes one. Exit codes are 0 or 1 and nothing else. The limit, credit and spend-cap messages are the format strings of ``protocol/src/error.rs`` (curly apostrophe included). A model that declines in prose leaves no marker at all.
- **rollout**: Leave the thread's rollout where Codex does: ``sessions/YYYY/MM/DD/rollout-<time>-<thread>.jsonl``.
- Line 91: Codex itself exits 1 after turn.failed; this is the stream saying failed while the exit code says 0

## opencode.py

- **Overview**: A fake ``opencode run --format json``: the event shapes of OpenCode 1.19.6 (the V1 line any-agent speaks), no model.  Shapes are V1's ``packages/opencode/src/cli/cmd/run.ts``: a tool row has ``callID`` and appears when it ends, an error is ``{name, data: {message}}`` and sets exit 1. A provider's content filter (a refusal) ends as ``step_finish`` reason ``content-filter`` followed by a ``ContentFilterError`` (``session/prompt.ts``). A rule that forbids a call answers the tool with ``permission.ts``'s DeniedError text and the run goes on. Compaction, the context window and quota are not in this stream. OpenCode 2.x (``@opencode/cli``) is another dialect: ``error: {type, message}``, other flags; no fake for it yet.
- Line 88: V1 sets exit 1 with its error line; this is the stream saying failed while the exit code says 0

## pi.py

- **Overview**: A fake ``pi --mode json -p``: the event shapes of the Pi coding agent 1.12.0, no model.  Shapes follow ``packages/coding-agent/docs/json.md`` and ``message-types.md``. What a reader must know: JSON mode exits 0 even when the last assistant message ended with ``stopReason`` error, aborted or length; exit 1 is only a startup failure (the missing-key text below was observed on 1.12.0). There is no refusal stop reason: a provider's refusal is ``stopReason: "error"`` with the provider's own word kept in ``rawStopReason``. Cost is per assistant message (``usage.cost.total``); compaction has its own events; the context window and quota are not in the stream at all.
- **error**: A model call that failed: the assistant message ends with stopReason error. ``retried`` adds Pi's own retries around it.
- Line 96: what Pi really does: the model call failed, exit 0
