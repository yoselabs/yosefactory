# serve: the local server behind the factory UI

    python -m yosefactory.serve <repo> [--port 8765] [--ui <folder>] [--allow-launch]
    python -m yosefactory.serve.fake /tmp/demo        # three fake runs at once, served, no model and no cost

One process on the loopback address. It reads the files the runner writes and serves one read model; it writes one file, the
intent log. Standard library only.

## The rule: the UI is never a second source of truth

| What the UI shows | Folded from | Written by |
|--|--|--|
| board cards, run state, slot of a run | `.yose/journal.sqlite` (read-only, by row id) and the run's event file | runner |
| transcript, status line, tokens, cost | `.yose/events/<run>.jsonl` | runner, executors |
| floor (slots: running, stuck, held, free, look) | the slot pool's own status (leases, leftovers) | runner |
| capacity lanes | the owner's usage ledger (`usage.ledger_path`, outside the repository) | agent executor |
| the always-on loop's rows (`loop`) | `.yose/loop/status.json` | loop |
| ticket | a tracker adapter; until one exists `.yose/tickets/<run>.json`, else the run's task | tracker |
| needs you: questions | `question` lines in the event file | runner |
| needs you: stuck, failed gate | silence since the last line; the run's own verdict | derived |

The server keeps no state of its own that is not a cache of those files: stop it, start it, and the same snapshot comes back.
A figure no file reports is `null`, never `0`.

## Writes: intents, confirmed by the runner

`POST /api/intents {run, kind: answer | approve | stop | retry, question?, value?}` appends one line to `.yose/intents.jsonl`
after checking it against the read model (the run exists, the question is open, the value is one of its options, a stop needs a
running run, a retry a run that is not). The same ask while one is pending is the same intent.

The server never acts on a run. The runner reads its pending intents (`hooks.RunRecord`) and confirms each with an `intent`
line in the run's event file; only then does the read model show the question answered or the run stopped.

- **stop**: honoured before a node starts and while it runs (`hooks.stoppable`). Mid-node, the process groups the node
  started in its slot are killed (`writers.stop`), the attempt is not journaled, the run ends as `stopped` and the lease is
  released. Running it again with the same id resumes it.
- **retry**: confirmed by the next `yose run` of that run id; asked again after 30 seconds it is launched again. With
  `--allow-launch` the server starts that command with what the run's record says it was started with; without it the retry
  waits for a person or for the always-on loop.
- **answer**: see below.
- **approve**: only for a question a run asked. A held landing is not approved here at all.

## A run asks the owner and waits (`hooks.asking`)

An agent node that ends its reply with `ASK-OWNER: <question>` (and optionally `OPTIONS: a | b`; `hooks.ASK_HINT` is the
sentence to put in a prompt) is not journaled. The question goes to the run's event file and the node reports `wait_until`,
the runner's existing way to say "could not go on": the run ends as `waiting`, its lease is released, and its slot is kept as it
is (PR 49). Nothing is repeated on resume: earlier nodes come back from the journal, the asking node runs again in the same
slot with every question and answer so far added to its feedback, and while a question is still open it does not run at all.
An answer from the UI to a run that is not running relaunches it under `--allow-launch`; otherwise whoever starts runs does.

## Held landings

`.yose/land.jsonl` (the lander's own log) is folded into the landing view. A `held` change is a needs-you item with no buttons
to send: its `url` is the pull request on GitHub, because the landing design lets nothing in the factory lift a hold. The row
turns `landed` ("merged by you on GitHub") when GitHub says the pull request is merged; the server asks `gh` at most once a
minute per held pull request.

## Event-file lines this adds (proposal, next to the ones in `events.py`)

    {"type": "run", "state": "start", "task", "workflow", "base", "budget_usd", "steps": [node ids]}
    {"type": "run", "state": "end", "result": "done|failed|stuck|stopped", "failed_node"}
    {"type": "question", "id", "text", "options": [], "kind": "question|gate"}
    {"type": "intent", "id", "kind", "state": "applied|rejected", "note"}

`yose run` writes the `run` lines. Without them a run has no verdict on disk, so a finished run and a dead one look the same.

## Read API

    GET /api/state                  the snapshot
    GET /api/stream                 server-sent events: `state` with the snapshot on every change (not on every tick)
    GET /api/runs/<run>/events      {offset, lines, name} from ?offset=: what tools/follow.py answers
    GET /api/runs/<run>/journal     JournalEntry[] for the contract's project()
    GET /events                     the newest run's events (or ?run=): the follow page of PR 41 works against it unchanged
    GET /api/session                {token} for the write

The snapshot's keys are the contract's shapes (the contract of shelf's `ui-contract`, checked against `factory_ui.snapshot_schema()`), named as the shell's sample data names them: `cards`
(`RunCard`), `slots` (`FloorSlot`), `queue`, `lanes` (`CapacityLane`), `questions` (`HoldQuestion`), `needRuns` (`RunNeed`),
`costs` (`CostRow`), `tickets` and `statuses` by run id (`Ticket`, `RunStatus`), `stages` by run id (`Stage[]` of the stepper),
`waitingRuns` (`QuotaWait` plus `run`), `landing` (`LandingState`; items carry `url` when GitHub was asked) and `cases`
(`{caseId, title, trials: Trial[]}` for the compare cube, which picks two). Two keys are the server's own: `runs` (state, health,
node in flight, `interrupted`) and `intents` (each with `pending | applied | rejected`).

## What the page is told besides the folded files (2026-12-31)

All additive and optional; the shapes were agreed with the page's thread and live in shelf's `typescript/contract`.

- **Questions** (`questions[]`): `freeText` (false for a `gate`, which takes only its options or an explicit `approve`), `context`,
  and `effects` keyed by option text. An agent supplies them with `CONTEXT: ...` and `OPTIONS: a => what it leads to | b => ...`
  (`hooks.ASK_HINT` says so). Typed text is an answer to a plain question; `approve` is valid only for a gate; the runner reads
  `RunRecord.approved(question)`, which is true only for an explicit approval.
- **Run lines** (`runLines[]`): `can` is exactly what the inbox accepts now (`stop` while live, `retry` when not live and not done);
  `doing {now, since?, said?, saidAt?}` (the command or step in flight, the agent's last words, 300 characters); `stopCost {keeps,
  loses}` written from the run's own journal and slot (only with `stop`); `pool` (the slot pool: the repository's name today).
- **`visit.last`**: when the previous visit ended. A visit is a run of requests to `/api/session` and the stream with no gap over 30
  minutes, kept in `.yose/visits.json`.
- **`waiting[]`**: `{kind: pull|feature, id, title, since, why: merge|review|stuck|question, url?}`; pulls come from the landing log, features from the
  feature records (refreshed every 5 seconds, since reading a feature asks git).
- **`warnings[]`** keep every field the detector gave and add the contract's: `kind`, `severity`, `scope`, `since`, `value`, `usual`,
  `unit`, `stage`, `text`, `score`, `evidence`, `actions` (only `stop`, `retry`). A dismissed warning comes back when its value
  grows by half or it turns `bad` (the value and severity at dismissal are kept in the intent row).
- **Landing** items of the ten newest pull requests carry the GitHub title.
- **New ideas**: `POST /api/intents {kind: "new_task", text, title?}` writes the owner's words, verbatim and signed `owner`, as a new
  feature record in the private records folder and answers `{id, feature, state: "pending"}`. It starts nothing: no agent, no
  run, so `--allow-launch` is not involved and a page cannot make the factory spend by posting it. Limits: 8000 characters, three
  unshaped ideas at a time (429 after that). Someone still has to ask for the draft (`yose feature draft`); the loop does not.

## Protection against other websites

Any page in a browser can call `127.0.0.1`. So: loopback socket only; the `Host` header must name this server (DNS rebinding);
a foreign `Origin` or a cross-site `Sec-Fetch-Site` is refused, reads included; no CORS header is ever sent; a write needs
`Content-Type: application/json` and a token that is new on every start and readable only same-origin; pages cannot be framed.
`YOSE_SERVE_HOSTS` (comma-separated bare host names, no port) adds names a reverse proxy in front of the loopback socket
may use, such as a `tailscale serve` name: each is then accepted as `Host` and as an `https://` or `http://` `Origin`. Unset, only
the loopback names are. The socket stays on loopback.
Other programs of the same user are not defended against: they can already write the runner's files.

## Known gaps

- shelf's any-question is not used: it is not among the packages pinned here, and the repository is outside this thread's
  access. `RunRecord.ask` / `answer` / `asked` are the whole surface it would sit behind.
- A question can only come from an agent node's reply; a shell node cannot ask.
- The stepper's `proof` (before and after) is not fed: no node reports it.
- Capacity lanes have no used percentage: the usage ledger records exhaustion and resets, not utilisation.
- A run's license in the status line comes from the usage ledger only; the harness is read from the agent's `start` event.
- The journal is read straight from sqlite-journal's table; a `runs()` on the shelf package would remove that coupling.
- `fold.py` repeats the arithmetic of `RunFollow` in the UI contract; a shared fixture test would keep the two honest.
- An event file that is deleted, or a journal that is replaced, stays in a running server's model until it restarts.
- The slot pool's status is asked every two seconds (it runs git in each slot), so a slot leased a moment ago can read free
  for that long.
- Two `yose run` processes for one run id are the fence's business, not this module's: the loser still writes its own verdict line.
- A trial's `sec` is first line to last line, so it includes time spent waiting for the owner or for quota.
- A stop mid-node leaves that attempt's time out of the stage's total, and the attempt is counted again on resume.
- `writers` (PR 49) reads and rewrites its file without a lock; the stop watcher is now a second thread calling it.

## Reader and runner constraints

### File readers and folds

`sources.read_from` returns whole lines after a byte offset. A partial final line waits for the next read; damaged lines are
skipped. `JsonlTail.poll` returns `(replaced, rows)` and restarts from zero when a file shrinks. `JournalTail` opens SQLite
read-only and never creates a file or table; a missing table or a writer lock waits for the next poll. `num` accepts finite
numbers, excluding booleans: missing, NaN and infinity remain unknown.

`RunFold` follows the token and command arithmetic of `RunFollow` in shelf's `ui-contract`, so the board and single-run view
agree. Malformed event values skip that line without losing later lines. A skipped branch never ran, so it is neither passed
nor failed; waiting before a node could start spends no attempt. A resume clears the old verdict and counts as a new start.

| Fold field | Meaning |
|--|--|
| `StageFold.since` | Set only while an attempt is in flight |
| `result` | Runner's verdict (`done`, `failed`, `stuck`, `stopped`, or `waiting`); empty before a verdict |
| `run_started_at` | Newest run start, including a resume |
| `steps` | Plan node ids in order |
| `wait` | `(node, until)` while waiting for quota or the owner |
| `plan_id` | Workflow version id, `<name>@<version>+<digest>`, when recorded |
| `uses` | One `StageUse` per node attempt, in order |
| `waits` | `{node, from, to?}` intervals spent ended as waiting |
| `last_failed` | Newest failed journal `(node, at)`, cleared by a later pass |
| `node`, `running` | Node in flight; command in flight and its start time |
| `acks` | Intent id to `(applied | rejected, note, at)` |

### Read model and views

`refresh` reads forward and consults external sources; `snapshot` uses only that state and its clock. GitHub is consulted in
`refresh`, never in `snapshot`. A replaced event file is folded again from its journal and new lines. Only launch rows from
the usage ledger belong here; gate and run rows have other readers. The ledger can live outside the repository through
`usage.ledger_path`.

Slot ownership selects the newest start among unfinished runs naming a currently leased slot. A resume writes no new slot
entry, so its run start counts as much as the entry. A run ended as waiting holds no process and is not live. No verdict and
no slot holder means the runner is gone; restarting resumes it. A run that has never started a node or leased a slot is
`ready`. A quota wait resumes when a license opens; an owner wait has blocked health. Quiet/stuck thresholds measure seconds
of silence, with three times the patience for a command in flight.

Questions count as answered only when the applied intent is newer than the last asking. Warning callbacks return
`{warnings: [...], by_run: {...}}`; warnings for ended runs are omitted because nothing remains to act on. A dismissal is the
owner's own statement and needs no runner confirmation; the newest statement per warning wins. Snapshot digests omit the
clock, so equal digests mean the UI has nothing new to draw.

`briefing.run_line` receives the model's state, health, title, slot, plan, asks and warnings. Active seconds exclude waits for
owner, quota or slot. Baselines require at least `MIN_HISTORY` finished runs of the same workflow name and version; missing
history never invents a usual. Stages list planned nodes first, then unplanned nodes that ran. Quota views exclude owner
waits. Case views include cases with trials, ordered by trial number; absent run files leave trial figures unknown. Their run
ids follow `case.run_id` (`case-<case>-t<number:03d>`). Loop status is the loop's atomically replaced
`{tripped, tickets: [...]}` file, or `None` before any loop runs. License status uses the newest launch, or an empty license
when there was none. Capacity lanes cannot infer utilization from the ledger; an exhausted window's reset is known only
when the latest launch reports it.

### Intents and runner hooks

`append_line` uses one append-mode write for a whole line so concurrent writers do not interleave within it. Submission holds
one process-local check-and-append lock, refreshes the model before validation, and returns an existing pending intent for a
double click. `IntentError.status` describes a refusal that wrote nothing. Pending intents are reread from files oldest first;
`all` also includes confirmed ones.

`dismiss_warning {id}` records an expected warning; `confirm_warning {id, action}` records a real one and validates its
`stop` or `retry` action like any other intent. Other actions are refused; confirming cannot itself clear a detector warning.

`RunRecord.start` records plan node ids in order, the workflow version id (name, version and digest of workflow, prompts and
scripts), and the plan's own name/version/digest. Calling it again is the requested retry. Its injectable clock supports
tests. `answer` confirms an available answer as it takes it (`approve` for approvals), otherwise returns `None`; `asked`
returns questions oldest first as id to `(prompt, confirmed answer or None)`. `stop_requested` confirms a stop once, and its
caller must then stop. A stop arriving during the last node is refused at run end so it cannot remain pending forever.

`StoppedError` is raised between nodes, preserving finished journal entries and releasing the slot. A stop arriving as a
node finishes keeps that work and stops before the next node. Mid-node polling kills process groups on every poll because
a node may start another process after the first kill. Questions consume newly arrived answers before checking whether to
wait. Only closing `ASK-OWNER` / `OPTIONS` lines count: quoted markers earlier in a reply do not ask a question.

### Adapters and HTTP lifecycle

Pool status runs Git in every slot, so answers are cached for `every` seconds. Warning scans read every event file and use
the same caching policy; the warning source is absent when its module is unavailable. File tickets remain the fallback until
a tracker adapter replaces them.

Relaunch requires a recorded workflow and task; otherwise it returns `False`. The new runner confirms the intent when it
starts. Arguments use `--name=value` so a task beginning with `--` remains a value. The server remembers the last launch per
run so two nearby asks start it once. A retry can launch again after the delay because the earlier process may have died
before recording its start. An answer to an ended waiting run can also resume it.

Landing policy is a display hint, not the lander's verdict. The newest log line per pull request wins, except a rejection of
an already landed request cannot undo its landing. `Pulls` maps PR number to `{state: open | closed, merged, title, url}`, or
`None` when unavailable. GitHub answers are fetched in the background at most once per `every` seconds per PR; readers
immediately receive the latest cached answer, initially `None`.

The HTTP watcher retries after refresh exceptions: a file caught mid-write must not end it. `Hub.wait` returns the next
snapshot after the seen version or `None` after timeout/shutdown. Stream disconnects end only that stream. `serve` returns a
loopback server with its watcher already running; callers run `serve_forever`. The handler requires this module's `Server`,
whose configuration and hub supply every endpoint.

`FakeRun.release` drops a lease without a verdict to model a dead runner. Fake slots need no Git repository; their named
leases are held only while fake runs own them.
