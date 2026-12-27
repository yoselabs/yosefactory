# serve: the local server behind the factory UI

    python -m yosefactory.serve <repo> [--port 8765] [--ui ui/apps/shell/dist] [--allow-launch]
    python -m yosefactory.serve.fake /tmp/demo        # three fake runs at once, served, no model and no cost

One process on the loopback address. It reads the files the runner writes and serves one read model; it writes one file, the
intent log. Standard library only.

## The rule: the UI is never a second source of truth

| What the UI shows | Folded from | Written by |
|--|--|--|
| board cards, run state, slot of a run | `.yose/journal.sqlite` (read-only, by row id) and the run's event file | runner |
| transcript, status line, tokens, cost | `.yose/events/<run>.jsonl` | runner, executors |
| floor (slots: running, stuck, held, free, look) | the slot pool's own status (leases, leftovers) | runner |
| capacity lanes | `.yose/usage.jsonl` | agent executor |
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

- **stop**: checked before every node (`hooks.stoppable` wraps the executors). The node in flight finishes; the journal keeps
  it; the slot is released; the run can be resumed with the same id. It does not interrupt a running agent.
- **retry**: confirmed by the next `yose run` of that run id; asked again after 30 seconds it is launched again. With `--allow-launch` the server starts that command with what the
  run's record says it was started with; without it the retry waits for a person.
- **answer / approve**: `RunRecord.ask()` writes the question, `RunRecord.answer()` returns the owner's answer once there is
  one. Nothing in the runner asks a question yet: landing (PR 46) is the first place that should.

## Event-file lines this adds (proposal, next to the ones in `events.py`)

    {"type": "run", "state": "start", "task", "workflow", "base", "budget_usd"}
    {"type": "run", "state": "end", "result": "done|failed|stuck|stopped", "failed_node"}
    {"type": "question", "id", "text", "options": [], "kind": "question|gate"}
    {"type": "intent", "id", "kind", "state": "applied|rejected", "note"}

`yose run` writes the `run` lines. Without them a run has no verdict on disk, so a finished run and a dead one look the same.

## Read API

    GET /api/state                  the snapshot
    GET /api/stream                 server-sent events: `state` with the snapshot on every change (not on every tick)
    GET /api/runs/<run>/events      {offset, lines, name} from ?offset=: what ui/tools/follow.py answers
    GET /api/runs/<run>/journal     JournalEntry[] for the contract's project()
    GET /events                     the newest run's events (or ?run=): the follow page of PR 41 works against it unchanged
    GET /api/session                {token} for the write

The snapshot's keys are the contract's shapes (`ui/packages/contract`), named as the shell's sample data names them: `cards`
(`RunCard`), `slots` (`FloorSlot`), `queue`, `lanes` (`CapacityLane`), `questions` (`HoldQuestion`), `needRuns` (`RunNeed`),
`costs` (`CostRow`), `tickets` and `statuses` by run id (`Ticket`, `RunStatus`). Two keys are additions: `runs` (state, health,
node in flight, `interrupted`) and `intents` (each with `pending | applied | rejected`).

## Protection against other websites

Any page in a browser can call `127.0.0.1`. So: loopback socket only; the `Host` header must name this server (DNS rebinding);
a foreign `Origin` or a cross-site `Sec-Fetch-Site` is refused, reads included; no CORS header is ever sent; a write needs
`Content-Type: application/json` and a token that is new on every start and readable only same-origin; pages cannot be framed.
Other programs of the same user are not defended against: they can already write the runner's files.

## Known gaps

- Capacity lanes have no used percentage: the usage ledger records exhaustion and resets, not utilisation.
- A run's harness and license in the status line come from the usage ledger only (license); harness shows `?`.
- The journal is read straight from sqlite-journal's table; a `runs()` on the shelf package would remove that coupling.
- `fold.py` repeats the arithmetic of `RunFollow` in the UI contract; a shared fixture test would keep the two honest.
- An event file that is deleted, or a journal that is replaced, stays in a running server's model until it restarts.
- The slot pool's status is asked every two seconds (it runs git in each slot), so a slot leased a moment ago can read free
  for that long.
- Two `yose run` processes for one run id are the fence's business, not this module's: the loser still writes its own verdict line.
