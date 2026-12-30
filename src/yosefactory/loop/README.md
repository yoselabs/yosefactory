# Loop operating constraints

`python -m yosefactory.loop run` takes ready tickets, launches `yose run` in separate
processes, resumes quota waits, and recovers after a kill or reboot. Start reading
at `supervisor.py`. `build` uses the local tracker until shelf dispatch is tagged.

## Durable state and replay

`.yose/loop/loop.sqlite` holds one row per ticket. Rows are the durable memory;
`running` records intent, while the kernel lock establishes whether a run lives.
SQLite uses WAL, synchronous FULL, and autocommitted statements, so each row is
old or new after a crash. Every tracker action may be replayed: the row records
intent first and result files remain until acted on. Renewal follows result
handling so a close or release just before a crash is not mistaken for a lost claim.

An uncertain claim counts against capacity and stays `claiming`; renewal resolves
it on a later pass. A lost claim retains its attempt number. A free, unchanged
lost ticket resumes the same run; an unchanged done or parked ticket never starts
on its own. Changed ticket text advances the attempt and creates a new run ID.
CLI retry clears the fingerprint so the next poll sees changed text. A UI retry
resumes the same run and records the request ID before acting, preventing repeated
launches when a dying run never confirms the request. Pending intents map run IDs
to `(kind, id)` pairs for answer, approve, and retry requests.

A halt handles already-written results before requeueing, preventing finished work
from running again. It retains the launch number so a successor can adopt a still
live child and recognize its result. Stop requests go to every run before any
forced kill, allowing grace periods to overlap. A new loop discards an earlier
loop's stop file. Parking kills the run before releasing its ticket. Tracker
outages leave results and rows available for retry; a failed note is harmless
because the row retains the reason. Owner stops do not count as factory failures.

Questions to the owner can take a day and consume no capacity for taking new
tickets. Quota waits block taking more tickets, which would only consume slots
while waiting too. A launch that found a live run or no free slot spends no launch.
Quiet events only produce a warning; the maximum runtime can still stop a run.
Runaway crashes, excessive launches (including quota wake-ups), and consecutive
parked tickets trigger the configured limits. Status rows are published only on
change to `.yose/loop/status.json` for file-only readers.

Before relaunching, the loop checks whether the owner already landed its work on
the base, avoiding another paid run. It recognizes merge ancestry and equivalent
squash/rebase patches. A branch on the base's first-parent line may have no work;
an unchanged tree also has no work. The squash comparison represents the branch
as a single commit. Missing refs, missing work, and Git failures mean uncertainty
and return false.

## Processes and documents

The child holds a kernel lease until shutdown completes; a duplicate launch exits
75. The child ignores SIGTERM so the runner can stop its agent before the wrapper
releases that lease. Each launch has a new session so a dying loop does not kill
it. Agents also create sessions, escaping the run's group. The loop and child
record descendants while their parent links still exist, then kill survivors.
Notes merge across observations so an orphan remains attributed to its run.
Signals require both PID and start token to match, avoiding reused PIDs; process
group leaders also have their groups signalled, with the explicitly spared PID
excluded. The child samples every 0.2 seconds: an agent orphaned inside that gap
can be missed, so the loop's own observation is a second net.

`Procs` keeps one folder per run with spec, result, output, and process-tree files;
events live separately. Results belong to a particular launch, never an older
one. Preparation only occurs for a dead run and discards the spent result. Results
are read again after a liveness observation in case the child just finished.
After a result appears, the wrapper gets time to exit. Child exit status is read
once for both removal and busy reporting. Forced termination also uses the child
handle in case a process note missed it.

Output goes to files because inherited pipes could stay open in descendants and
block the wrapper. JSON documents use any-json-doc with fsync, a temporary file,
and atomic rename: readers see a whole object or absence. The object decoder must
raise ValueError for invalid JSON shapes because Doc catches ValueError, not
TypeError, and exposes absent/invalid documents as None.

Exit 0 is done, 1 failed/stuck, 75 waiting, and 2 a refusal before work starts.
Refusal classification uses its own kind field, not text quoting a refusal. A
launch without an answer uses the last log line as its terminating exception.
Results carry the run states done, failed, stuck, waiting, stopped, or the launch
states no_slot and error. A waiting result uses quota or owner; events after the
latest start identify owner questions when the result lacks that distinction.
`Seen.progress_at` is None when no events were recorded.

## Settings, tracker, and CLI

Machine settings load defaults, `.yose/loop.toml`, then non-None command-line
values; unknown setting names fail. They live outside Git-ref-based `yose.toml`
because capacity and timing describe this machine. Holder identity must survive
restart: the remembered name wins over a hostname that may change with networks.
`max_parallel` counts held tickets including waits that retain a slot; `poll_s`
and `renew_s` control tracker queries and claim renewal. `spawn_grace_s` allows
the child time to show its lock. `kill_grace_s` allows the runner to stop its own
agent (any-agent takes five seconds) before force. Crash backoff starts at
`backoff_s` and doubles. An unspecified quota wake time uses the fallback wait.

The tracker protocol mirrors shelf any-tracker dispatch (PR 636) so adoption can
replace imports. Tickets adds text and note, corresponding to history's latest
entry and comment. LocalTracker uses a file lock for every call and atomic,
synced replacement for writes, supporting concurrent CLI and loop users. Writes
commit only after successful context exit; exceptional operations must not commit
partially changed tasks. A lease expires after `lease_s` and becomes claimable,
but an expired lease nobody reclaimed still belongs to its stored holder for
renewal, release, and close (the any-tracker rule).

The default direct workflow lives beside the factory source and was retained by
the workflow comparison. The UI server starts and ends with the loop so one
command starts the factory; once/no-ui modes avoid starting it.

## Crash injection

`YOSE_LOOP_DIE_AT=claim.after` exits immediately without cleanup. A suffix `:2`
selects the second hit. With no variable, a point costs one dictionary lookup.

| Point | Durable boundary |
| --- | --- |
| claim.before | intent row written, tracker claim not taken |
| claim.after | tracker claim taken, row still claiming |
| launch.before-row | spec written, row still queued |
| launch.before-spawn | row running, no process yet |
| launch.after-spawn | process alive, loop dies beside it |
| finish.before | result read, no action yet |
| finish.closed | tracker closed, row still running |
| park.released | failure noted and released, row still running |
| wait.before | quota wait read, row still running |
