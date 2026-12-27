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

## Protection against other websites

Any page in a browser can call `127.0.0.1`. So: loopback socket only; the `Host` header must name this server (DNS rebinding);
a foreign `Origin` or a cross-site `Sec-Fetch-Site` is refused, reads included; no CORS header is ever sent; a write needs
`Content-Type: application/json` and a token that is new on every start and readable only same-origin; pages cannot be framed.
Other programs of the same user are not defended against: they can already write the runner's files.

## Known gaps

- shelf's any-question is not used: it is not among the packages pinned here, and the repository is outside this thread's
  access. `RunRecord.ask` / `answer` / `asked` are the whole surface it would sit behind.
- A question can only come from an agent node's reply; a shell node cannot ask.
- The stepper's `proof` (before and after) is not fed: no node reports it.
- Capacity lanes have no used percentage: the usage ledger records exhaustion and resets, not utilisation.
- A run's harness and license in the status line come from the usage ledger only (license); harness shows `?`.
- The journal is read straight from sqlite-journal's table; a `runs()` on the shelf package would remove that coupling.
- `fold.py` repeats the arithmetic of `RunFollow` in the UI contract; a shared fixture test would keep the two honest.
- An event file that is deleted, or a journal that is replaced, stays in a running server's model until it restarts.
- The slot pool's status is asked every two seconds (it runs git in each slot), so a slot leased a moment ago can read free
  for that long.
- Two `yose run` processes for one run id are the fence's business, not this module's: the loser still writes its own verdict line.
- A trial's `sec` is first line to last line, so it includes time spent waiting for the owner or for quota.
- A stop mid-node leaves that attempt's time out of the stage's total, and the attempt is counted again on resume.
- `writers` (PR 49) reads and rewrites its file without a lock; the stop watcher is now a second thread calling it.
