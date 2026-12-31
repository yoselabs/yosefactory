# Factory implementation constraints

## `land`, `land_guard`, `land_policy`, `protected`

Landing needs its own clone: agents can write the config, hooks and refs shared by
slot worktrees. Hardened Git, disabled replacement refs, and matching fetch/push
locations keep those writes from redirecting the policy or delivery. The landing
checkout is separate from recyclable task slots.

Only policy from the target branch can authorize a landing; a change cannot grant
itself permission. Missing or disabled policy stays off, and misspelled settings
must fail closed. Policy patterns add holds; they cannot remove factory holds.
Existing tests need owner review because they judge the change; new test files do
not need that hold. Case folding protects the real configuration on case-insensitive
filesystems. Shell patterns cross directory separators.

The checked merge must be the delivered commit. A moving target requires rebuilding
and checking again; batch bisection identifies the first failing merge before
retrying the survivors. Gate output is untrusted local text: it stays out of the
landing log and GitHub messages. Messages contain factory-written states and paths.
A failed audit mark or comment must not prevent a completed landing reaching its log.

Run publications are handed off by the coordinator after nodes finish, never by a
worker step. Its separate clone uses independent objects under `.yose/landing`;
slot commands cannot write it. Off policy needs no clone or extra GitHub calls.
The target policy is re-read before landing; holds and the strict sandboxed gate
precede readiness. Runs deliver the exact verified head, holding a diverged target
rather than generating another commit. Manual and batch landing retain merges.
The run journal saves the handoff verdict; ancestry recovers a delivery interrupted
before journaling without pushing again. Only receipts before publication select
the head. The landing key is hidden even outside home, and an overlap with a required
sandbox path fails closed. No step registry or agent tool exposes the handoff.

## `learn`, `lessons`

Proposals are recomputed rather than queued, so history cannot accumulate a second
backlog or switch on a lesson. Only owner commands persist acceptance or rejection.
Proposal identity includes its text, not its supporting counts: acceptance must bind
to exactly what was shown. An open ticket answers its cause until its fix lands;
a later recurrence becomes new evidence. Bursts and environment failures need
repairs rather than prompt rules.

Rules need concurrent holdouts: before/after comparisons confound unrelated changes.
Assignment depends on the task and lesson so retries get consistent treatment.
Tasks count once; mixed treatment supplies no comparison. Outcomes include failures
as well as the cause, so stopping work before its check cannot look like improvement.
Trials and later reviews must keep proving benefit; an ended rule cannot be revived
by later history. Holdouts continue after acceptance to permit that review. Invalid
lesson files must fail rather than silently erase the owner's accepted constraints.

## `mlflow_export`

MLflow is an optional local viewer, never factory authority. Lazy imports keep
collection usable without it; telemetry settings must precede import. The default
SQLite location must not depend on the caller's working directory. Missing counts
are unknown, not zero, and a scorer's file distinguishes hidden-check evidence from
a run's own success. Export reuses the factory run ID to avoid duplication. MLflow
stamps export time as its start, so the recorded end adds trial duration to that
start to display the actual elapsed time.

## `resume`

Only matching stage name, version and input digest permit journal reuse. Interrupted
stages run again. The guarded write must fail when its writer loses ownership,
preventing stale results from becoming resumable work.

## `review`, `steps`

Review is advisory: failure, timeout or unreadable output means unavailable, never
approval, and must not make the workflow node fail. Keep the verdict at the start of
truncated output. The full review lives outside the slot to avoid committing it with
the change. Git diff's exit code 1 means differing content, not an execution failure.

Workflow names cannot select arbitrary imports; named steps use the fixed registry.
The ordinary gate runs through blueprint, so recipe preflight treats it separately.
Owner questions use the shared asking hook: waiting releases the lease and resumed
feedback supplies the answer, which later workflow conditions can inspect.

## `routing`, `usage`

Routes and usage state belong outside agent-writable slots: a run must not choose the
next run's executable, sandbox or credits. Waiting briefly for a license preserves
its warm prompt cache. Separate model caps, including Fable's weekly cap, provide
spare capacity without treating the whole license as exhausted.

Only vendor evidence closes quota, and only finished launches can reopen it. Unknown
or expired reset times need a bounded retry; resets beyond eight days are suspect
because supported plan windows are at most a week. Subscription token prices are
not necessarily money spent. Unvalidated event values can be unhashable, so tuple
membership must not be replaced blindly with set membership.

## `watch`, `watch_base`, `watch_live`

Warnings inform; they cannot stop runs. Thresholds are policy choices, not measured
facts. Historical comparisons need enough finished runs, and missing measurements
cannot imply zero. A missing cost in any launch invalidates that run's cost estimate.
Retry failures are counted per gate, including gates that return to the same agent.
Resumes use the newest segment for in-flight trouble and all segments for spending;
waiting between segments is not execution time. Budgets cap individual attempts.

Silence alone is already handled by the read model. Abandoned runs are not slow
live runs, and old runs should not warn indefinitely. Reconnect lines from one blip
count as one incident. Torn JSON lines can be a writer mid-append. Missing or invalid
workflow plans must still allow flat event checks, so plan imports stay lazy and
compilation failures are contained. `Warning_` avoids the builtin `Warning` while
preserving the existing public record identity. CLI description text remains explicit
because argparse displays it.

## `writers`

A runner's kernel lease can disappear while a child still writes. Track process
groups so those slots remain occupied. Process IDs can be reused, so identity also
needs start time and boot identity. `ps` locale and timezone must be fixed across
writers and readers; macOS sysctl lookup must work with a narrowed PATH. Cache only
a known boot answer, retrying failed lookups.

Unknown boot IDs, legacy unknown markers, missing leaders with surviving members,
and legacy incomparable start times must conservatively keep a slot busy. A known
foreign boot is stale; another user's reused group is not ours. Cancellation must
also prohibit the surviving node thread from launching again.


## `adapters`

any-agent owns CLI argv, streams and outcome classification; adapters add factory
environment, permission and report policy, shared by the conformance tests. Worker
environments are allow-lists so factory secrets cannot leak accidentally. A supplied
base is already project-filtered; only the CLI's own allowed names are added.
Failed runs become reports, but signals to the factory still propagate.

Claude direct mode uses its classifier; sandbox mode additionally requires caller
settings so it cannot silently run direct. Codex sandbox mode disables networking
and defaults to workspace-write (read-only is also supported); direct mode has no
sandbox or reviewer and is reserved for work such as Unity that cannot run boxed.
Approval is never because no person is present to answer. OpenCode only launches
sandboxed (macOS sandbox-exec); Pi has no native sandbox and only launches direct.
An unspecified place uses the adapter default. Claude alone reports plan-credit
billing; disabling credits stops at its first report. Resume uses the earlier
session ref; stop requests travel through any-agent's watcher as `caller`.

Model refusal comes only from CLI stop reasons, never answer wording. Claude error
results without an answer contain raw stream text, which must not become an answer;
early-stop subtypes count as failure regardless of is_error. Measured failure reasons
precede quota evidence: a timeout stays a timeout. Tool denials are listed separately
and cannot explain a later failure. Denied secret access requires changed place or
rules, not a retry; exhausted launch budgets require owner action because retrying
spends again. Login and credit failures also require owner action; exhausted quota
windows can wait or switch licenses. Raw results remain available for the ledger.

Unknown counts and costs are None, never zero. OpenCode accounting distinguishes
free runs from missing prices; Pi needs an actual step cost because its zero may
mean no known price. Context supports typed any-agent 0.42 data and pinned 0.40's
rounded context_k fallback; tokens describe the last request, peak and window, with
compactions counted separately.

## `agent`

Prompts stay inside the workflow folder (or slot fallback); include only dependency
outputs so they do not grow with the whole workflow. Unreadable prompts fail before
launch. Permission modes nest inside the outer box. Process groups keep the slot
occupied even if the runner dies. Each default call creates a fresh executor so one
run's exhaustion cannot leak into another; without a ledger, quota memory is local
to that executor. Every launch records routing evidence and comparable usage.

Vendor exhaustion moves to another license; no available license means waiting.
Throttling without a quota-window event waits without spending a retry. A dead CLI
or API failure gets one more launch; completed work survives even when its last
request closes the license. Stopped runs never relaunch. Spare quota comes from the
newest nearly expired weekly window (currently only Codex reports it), read from
the factory's own home; unknown adapters stay quiet during quota checks and fail
at launch. For refused credits, the last plan window supplies the reopening time.

Timeouts that leave git-visible work hand it to the next check: the check judges
completion, and no agent's word authorizes publication. Advisory failures become
output for the next check; quota waits still wait because nothing ran. Exit zero
without a result event is failure: raw stream is not an answer. Error details take
precedence over dead-CLI stream tails. Verdicts lead truncated output so people and
retry rules can distinguish failures. Usage reports include unknown counts/costs;
stopped or interrupted launches are partial, never silently complete.

## `runner`

If the slot offers a `bootstrap` recipe, runs prepare it in the repository box before steps, once per slot and input fingerprint;
the install step then skips its `just bootstrap` fallback. A failure reports its output and leaves the slot unready for a retry.

Runs freeze prompt texts in the journal before any step and reuse them on resume;
older slot-based runs without that record require a new run id.

The runner owns order, retries and journal reuse; executors own node work. Slots may
be pooled worktrees or isolated case checkouts. Unsupported plans fail before work
starts. Run IDs enter commands, branches and paths, so reject shell, path and option
syntax. A resumed ID must keep the same workflow and task: changed journal keys
would otherwise rerun everything in a slot already modified by the first run.
The initial HEAD persists independently of check receipts. Workflow prompts/checks
come from home rather than the agent-writable slot so the worker cannot edit its
instructions or judge; None retains the slot fallback.

Record the lease before settling saved work so a kill cannot lose it. Use the latest
recorded slot because a waiting run may resume elsewhere. Waiting saves work and
releases the slot, potentially for hours; ended runs park leftovers for later recovery.
Guard ownership before launching work that could no longer be journaled. Lease
recording catches BaseException solely to release the lease and re-raise.

Quota waits journal nothing and spend no attempt. Budgets cap individual agent
attempts; a budget failure or pre-existing final failure needs owner action rather
than another spending retry. Retry counts track failures, not visits caused by other
nodes; passing resets consecutive identical failures. Retried nodes lose stale
outputs/skips. Branch decisions reuse outputs on resume without journaling skips.
Older journals omit final, so serialize it only when true. Recorded ran entries
exclude journal hits; receipts carry earlier check evidence to the next check.
Failure identifies what the failed node said; skipped nodes include false conditions
and skipped dependencies, while parked names recover leftover work.

Node threads keep the event loop free but cannot themselves be cancelled: halt their
children so the thread can return. Feedback truncation keeps the start naming the
failure and the tail containing the last error.

## Permissive loop settings

The loop loader checks setting names, but does not validate or coerce values. Its
constructor-only `_overrides` input preserves that contract, including lists,
tables, booleans and TOML dates supplied for otherwise annotated fields. It is an
`InitVar`, so it is absent from stored fields, serialization, equality and the
accepted setting names. `None` command-line overrides still leave file values in
place. Frozen assignment occurs only during construction; `named()` retains the
same replacement behavior. Validation would be a separate behavior change.

## PR 84 merge constraints

Refusal evidence includes the harness refusal marker as well as stop reasons. The
pinned any-agent typed usage omits cache writes, so accounting supplies that count.
Codex cannot enforce a launch budget; its notice must reach the outcome alongside
tool denials, including when a result event is missing. Invalid tiers fail before
launch. Final nodes receive the original failed node and reason even on retries.

Tuple membership preserves acceptance of unhashable event values. Exact accounting
and epoch assertions must not gain a floating-point tolerance during cleanup.

## box.py

The process boundary for every factory agent launch.

Hide HOME, then reopen this launch's work, login and installed tools. No enforcement means no launch.

The git folder ``slot`` is a checkout of; ``None`` for no repository, or no git for the agent to use one with.

The entries of the launching harness's own folders to reopen, each with whether it is read-only.

Where this launch's transcript goes. The factory reads it for usage and quota, so it must outlive the box, and it must
    not be a folder that holds the owner's other transcripts.

Codex keeps every session in one tree under its home, so factory launches get a home of their own.

``env`` pointing the harness at the home its factory launches use.

``argv`` with each slot's ``.git`` read-only: the factory runs git there outside the box, and obeys what it names.

Keep tool commands usable when HOME's mask removes their symlinks and mise shims.

Tool roots cannot reopen a login or transcript tree just because the owner put it on PATH.

# outside HOME: visible already

# What is on PATH is there to be run. A virtualenv's interpreter needs the folder above its ``bin`` too.

# Script CLIs load their adjacent packages; Claude's native installs keep versions together.

# where a pnpm-installed CLI (codex) keeps the code its shim runs

# Rebuilt every time: an earlier run could have put its own file where the owner's settings belong.

# A link could point anywhere in HOME, and reopening it would open that place.

# folder would be writable. The slot stays writable inside its frozen parent.

# The journal, leases and fences sit beside the slots. HOME's mask already covers them there; a repository in a temporary

# inside the slot: a case run's own repository, the agent's to write

# hidden. The login is writable (token refresh); the rest can execute or instruct outside the box later, so is read-only.

# What a CLI needs of its own folder. Everything else there (other projects' transcripts, file history, backups) stays

## proc.py

Run a child command to its end, or to its time limit: the one place the factory starts a process it must be able to stop.

Run ``argv`` in ``cwd`` and return its exit code and everything it printed (stdout and stderr together).

    The code is ``None`` when the command ran past ``timeout``: its whole process group is killed, so nothing it started
    goes on writing, and what it printed until then is returned. A command that cannot be started is exit 127 with the
    reason as its output. Bytes that are not UTF-8 are replaced, never raised. With ``slot``, the child is noted as a writer
    of that slot for as long as it runs (:mod:`yosefactory.writers`).
    

# the command ended: nothing it left in the background may go on writing in the slot

# inside the try: a child that could not be noted is killed, not left running

## app.py

Every slot of ``repo`` with its state and, when blocked, the files and a prompt to open it in Claude Code.

Load a workflow file and print the plan it compiles to; nothing runs.

        ``digest`` covers the file, the prompts it names and the script folders its commands use; ``version`` is the id a run records.
        

Run ``just check`` in ``repo`` and return the result blueprint recorded, with the failed steps' log tails.

Judge ``<intake>/record.json`` against ``<intake>/source.txt`` and return the findings, ticket states and digests.

        ``answers`` is a JSON file mapping a decision id to the option id the owner picked. ``<intake>/review.json``,
        when present, is the second reader's review; its objections are findings.
        

Run ``workflow`` for ``task`` in ``repo``; run it again with the same ``run_id`` to resume a run that died.

        ``budget_usd`` caps what one attempt of an agent node may spend; leave it out for no cap. Agents run where the repo's
        ``yose.toml`` on ``origin/main`` says: ``direct`` (the default) or ``sandbox``. Licenses, models and waits come from
        the owner's ``~/.config/yose/routes.toml`` when it exists. State ``waiting`` means no license had quota: run again at ``wake_at``.
        What the run did is appended to ``<repo>/.yose/events/<run_id>.jsonl`` as it happens.
        

Freeze ``task`` at the commit ``ref`` points to now, with a digest of the files bootstrap reads; returns the case id.

Run ``workflow`` on a captured case in its own isolated checkout: the same commit, task text and environment every time.

        Each call is a new numbered trial with its own run id; pass ``trial`` to resume a trial that died. The result is written next
        to the trial record under ``.yose/cases/<case>/trials``. A trial is a run like any other: same place, routes, usage ledger
        and event file (named by its run id).
        

Log every finished trial under ``.yose/cases`` to a local MLflow store, one MLflow run per trial, to compare workflow versions.

        Needs the ``mlflow`` extra (``uv sync --extra mlflow``); the factory works without it.
        ``store`` is a local SQLite URI (default ``<repo>/.yose/mlflow.db``), no server, no telemetry.
        View with ``mlflow server --backend-store-uri <store>``.
        

Merge pull request ``pr`` into its target if its head is still ``head`` and the repo's policy allows it.

        Command line only: no agent reaches it through the MCP server. ``repo`` is the lander's own clone, never one with slots.

        Off unless ``[land]`` in ``yose.toml`` on the target branch says ``enabled = true``. The merge is built on the target's
        current tip, must pass the gate, and is pushed as a fast-forward; one landing runs at a time. A change the policy
        holds comes back ``held``: the owner merges that one themselves.
        

Land several pull requests with one run of the gate: ``prs`` is ``number=head,number=head`` in landing order.

        Each one must pass every rule of ``land pr`` on its own. The ready ones are merged one on top of the other and checked
        once; a red batch is bisected to the pull request that breaks it, which is taken out before the rest is checked again.
        

Revert the commit ``sha`` (full id) that this factory landed: the revert must pass the gate and is a fast-forward.

Count repeated causes in ``repo``'s run history and list at most a few proposals; nothing is written or changed.

Accept ``proposal`` (an id from ``learn``) into the tracked lessons file; ``text`` replaces a rule's wording.

Say no to ``proposal``; the same cause is not proposed again for three months.

Mark a ticket lesson fixed; if its cause comes back afterwards it is proposed again.

Delete from the lessons file every entry that ended more than three months ago; returns the ids deleted.

## slots.py

A pool of prepared checkouts (slots) that runs lease one at a time.

A slot is a git worktree under ``<repo>/.yose/slots`` (ignored by git locally) kept between runs, so a run reuses its installed
dependencies and warm caches instead of building them again. A lease is a kernel lock (``any-lease``): two runs never hold one
slot, and a holder that dies frees it. A slot with leftovers is blocked, never cleaned: it may hold work worth keeping.


Every slot is leased or blocked; ``blocked`` carries what a person must look at.

A slot with leftovers: which files, and a prompt to paste into Claude Code at its path.

The slot a run recorded was leased by another run since, so the run cannot be resumed in it.

A slot held for one run; ``release`` (or leaving the ``with``) frees it.

The slots of one repository. ``ambient`` is the environment git starts from, read once by the caller.

    Git runs hardened (no hook, no fsmonitor): an agent in a slot can write the config and hooks the slots share.
    

Make slots ``slot-1`` .. ``slot-<count>`` at ``base`` where they do not exist; returns every slot name.

        A slot git lost track of is healed: a folder that is gone is added again, and a folder whose checkout record is
        gone is attached to a new one with its files untouched, so what differs from ``base`` blocks it like any leftover.
        

Hold the pool's one setup lock: whoever fetches or makes slots in this repository does it alone.

        Taken again by the holder itself it is a no-op. A start that cannot get it within ``wait_s`` raises
        :class:`NoFreeSlotError`: another start has been setting up for that long.
        

The run's own lock, held by the one process that runs it; ``None`` when another process holds it (the run is going).

The slot a living runner holds for ``run_id``, by the slots' own notes; "" when none says so (it has not leased yet).

Drop git's record of the slot at ``path`` when its folder is gone. Only this one path: a missing checkout that is
        not the factory's slot is somebody else's to clear, and a locked one stays (git refuses, and so does the add).

Whether ``path`` is its own checkout. Without a valid ``.git`` git answers for the repository around the slot.

Give the files in ``path`` a checkout record at ``base`` without touching them: nothing is deleted or rewritten.

        A ``.git`` that is a folder is not ours to replace; the slot is left as it is for a person to look at.
        

Every slot as it is now: leased, blocked (with files), or free. A blocked slot reads free again once it is clean.

Whether a living runner holds the lease of ``name`` right now (a dead run's leftover process does not count).

Lease the first free clean slot and move it to ``base``; blocked ones are skipped, never cleaned.

        A slot git cannot move to the base, or that is not clean once it is there, is given back and counted as blocked:
        the next free slot is tried. A ``base`` that names no commit raises git's error.
        

Detach the slot at ``commit``; returns why it cannot be leased: git's refusal, or what is left over there. Empty when clean.

        Detached: a reset would move the branch the last run left checked out, and drop its commits.
        

Take back the slot ``name`` as it was left, for a resumed run: no reset, and its own leftovers do not block it.

        Raises :class:`NoFreeSlotError` when the slot is gone or another run holds it, and :class:`SlotReusedError` when
        another run leased it since: the work this run left there is no longer what the slot holds.
        

Where the label of the run that last took a fresh lease of ``name`` is kept, beside the slot.

Commit what an ended run left in its slot to the branch ``yose/parked/<label>`` and return that name; "" when clean.

        A run that ended (done, failed or stuck) will not come back for its leftovers, and a slot with leftovers is blocked
        for every later run. Nothing is thrown away: tracked edits and untracked files are all in the commit, on a branch
        of their own, and the next lease starts detached at its base. A nested repository (a folder with its own ``.git``) is
        parked as its files, not as a link to a commit only that folder has; its ``.git`` stays in the slot. Hooks do not run.
        When the commit cannot be made the slot is left as it is, blocked, for a person to look at.
        

Save what a waiting run has in its slot as one commit on ``yose/waiting/<label>`` and leave the slot clean; "" on failure.

        A run that waits (for quota, for its owner) gives its lease back, maybe for a night, and any other run may take the
        slot meanwhile. The commit holds every tracked edit and untracked file on top of the run's own ``HEAD`` and names the
        branch that was checked out, so :meth:`resume` can put the work back in any slot. The branch appears only once the
        commit is whole (it is built beside the slot's index), so a kill at any point loses nothing. Files git ignores
        (installed dependencies, caches) are not in it: they stay in this slot and are there again only when the run gets
        this slot back, which :meth:`acquire` favours by offering it to other runs last. When the commit cannot be made the
        slot is left as it is: blocked if it has leftovers, for this run to come back to.
        

The slot for a run that comes back: ``name`` as it was left, or, after a wait, any slot with the saved work put back.

        A run that did not wait (its runner died) gets :meth:`reacquire`, unchanged. A run with work saved by :meth:`shelve`
        gets its own slot when no other run took it, else a fresh one at ``base``; the saved commit's files are laid out as
        uncommitted work on the run's own ``HEAD``, on the branch it had checked out. Doing it twice gives the same slot, so
        the saved branch is kept until the caller has recorded the slot and calls :meth:`settled`.
        

Drop the work :meth:`shelve` saved for ``label``: the run has it in its slot again and the slot is recorded.

Git as the factory, with no hooks; ``index`` names another index file than the checkout's own.

Put every tracked edit and untracked file of ``path`` in the index; a nested repository goes in as its files.

# a nested repository: ``add -A`` recorded a link to it, not its files

# taken by another run since, or gone

# clean: the slot now holds exactly the commit

# saved all the same: the slot stays blocked for this run

# what this run's dead runner left running would write beside the nodes about to run again

# e.g. the folder of a nested repository, which the checkout leaves behind

# e.g. the ``index.lock`` of a git that was killed in this slot

# may have become dirty before we got the lock

# another run took it between the status read and now

# A slot a waiting run left is offered last: the dependencies it installed there are not in what it saved.

# held by a run, or a dead run's process still works in it

# index at the base, files as found: the difference reads as leftovers

# the stale pointer names a record that no longer exists

# Not ``run/<id>``: that key is the loop's, held by the process that starts this one.

# a registration whose folder is gone (``.yose`` was deleted) refuses the add

# two starts at once would both add the same checkout, and git would refuse one or both

# git records real paths (macOS: /tmp is /private/tmp); a slot is named the way git names it

# free | leased (a run holds it, or a dead run's process is still alive in it) | blocked

## fakes.py

A world for trying a workflow with no model: a small repo with a bug, a bare origin, and fakes on PATH.

``claude`` runs the Python it is handed (``prompt`` and ``again`` are given, ``answer`` is read back); ``uv`` stands in for the gate
and ``gh`` for GitHub. Used by this repo's workflow tests; a workflow author can use it the same way.


Build the repo, its origin and the fakes under ``tmp_path``; ``workflows`` is the folder the workflow files are in.

Run a shipped workflow with ``agent`` (Python source) as every agent step; the run's result as ``yose run`` prints it.

Node ids in the order they ran; a failed visit ends in ``!``.

Subjects of the commits the run pushed, newest first.

# pyrefly: ignore[not-iterable]

# 1 is a run that ended failed or stuck, 75 one that waits: the result is still on stdout

## adapters.py

# Claude says it stopped early, whatever is_error says

# Without a final result Claude's summary.text is raw stdout; evidence.last is the parsed assistant message.

## runner.py

Run a compiled workflow plan: a leased slot, each node by its executor, every finished node journaled, retries back to earlier nodes.

The runner decides order, retries and what is kept; executors decide what a node does. A run that dies is resumed by running
it again with the same ``run_id``: successful nodes and failures that led to workflow retries are replayed. A failure that
belongs to a completed failed/stuck run is tried again; replay keeps the workflow retry budget already spent.


Where a run gets its working folder: ``Pool`` (shared worktrees) or a case's isolated checkouts.

The plan uses something the runner does not run yet; nothing was started.

``wait_until`` (epoch seconds) says the node could not start yet (no license has quota): nothing is journaled, no attempt is
    spent, and the run stops as ``waiting``. ``final`` says another attempt cannot change this failure (it was there before the
    run touched anything): the node's retry is not taken and the run ends ``failed``.
    Measurements describe the terminal agent launch, with None for figures it did not report; other launches stay in the ledger.
    

What an executor is given: the task, the slot it works in, earlier outputs and what the last failure said.

    ``events`` is where an executor records what it does as it happens; ``None`` records nothing. ``place`` is where the project's
    agents and checks run. ``home`` is the folder the workflow file is in: its prompts and check scripts are read from there, not
    from the slot, so the agent working in the slot cannot edit what instructs or judges it; ``None`` means the slot.
    ``base`` is the HEAD recorded at the first lease, kept across resumes independently of check receipts.
    

``state``: done | failed (a node failed with no retry left) | stuck (two identical failures in a row) | waiting (a node
    could not start before ``wake_at``; run again with the same run id then).
    ``failed_node`` is the node that stopped the run; it is empty when every failure was retried away.

Run ``plan`` for ``task`` in a leased slot and release the slot at the end, however the run ends.

    ``budget_usd`` caps what one attempt of an agent node may spend; ``None`` sets no cap. ``events``, ``place`` and ``home`` reach
    every executor through its :class:`Context`.
    

Refuse a run id that could be read as shell, a path or an option: it names a branch and a file and is put into commands.

A run id is being resumed with another workflow or task than it started with; nothing was run.

Record what the run started with, or refuse a resume that differs.

    The journal key of every node holds the plan digest and the task, so a resume with either changed would miss every
    entry and run all nodes again in the slot the first start already worked in.
    

The slot the journal holds for ``run_id``, or None for a run that never leased one.

The run's slot: the one it recorded if it has one (a resume keeps its own work), else a fresh lease, recorded.

``shared`` carries what every node of the run gets; outputs, feedback and attempt are set per node.

Empty when the workflow retries; otherwise the state that stops this run.

Keep reported measurements; outcomes without them retain the old journal shape.

Old entries have no measurements; new entries restore the typed token counts.

True, and noted in ``skipped``, when the run took another branch than the one ``node`` is on. Nothing is journaled: the
    same outputs decide it the same way on a resume.

One attempt of one node, in a worker thread (a node takes minutes: the event loop stays free), with its events.

# the start names what failed, the end holds the last error

# The thread cannot be cancelled; what it launched can be stopped, and then the thread returns by itself.

# The launch's cap was reached, or the failure preceded the run's work: only an explicit rerun may spend again.

# Include the timestamp: an identical failure written by an interrupted rerun is a different entry.

# a retry is spent by a failure, not by a visit another node's retry caused

# "the same failure twice in a row" ends at a pass

# fenced out since the last node: stop before a launch that could not be recorded, in a slot no longer ours

# Replay the retry history, but give the failure that stopped it another try.

# only now: a kill before the slot is recorded must find the saved work again

# the last one: a run that waited may have come back in another slot

# Park the work so the slot is free; a rerun can restore it through pool.resume.

# It may wait for hours and comes back in whatever slot is free then: its work is saved first, the slot is free meanwhile.

# what ``failed_node`` said when it stopped the run: the reason a caller shows

# nodes off the branch the run took (their ``when`` was false, or all they depend on was skipped)

# the branch that holds what the run left uncommitted in its slot; empty when it left nothing

# (node id, attempt, ok), in order, journal hits excluded

# what earlier checks recorded (``flow.receipts``), for the next check

## __init__.py

"""yosefactory v2."""

## agent.py

# the verdict leads; only the text is cut from its tail

# the error first: a dead CLI's "text" is the tail of its raw stream

# Exit 0 with no result event: the run ended before it answered, and what it printed is raw stream, not an answer.

"""A run that did not finish leads its output with the verdict (``refused``, ``denied``, ``limit``, ``credit``, ``budget``,
    ``login``, ``timeout``, ``stopped``, ``failed``), so a retry rule and a person can tell the cases apart by the first word."""

"""How much of the launch's usage is on record: ``complete`` (the CLI's own final figures), ``partial`` (the steps seen
    before the run was stopped or died) or ``unknown`` (nothing was reported). A stopped launch is never silent about it."""

# the plan window that ran out: its reset is when the license opens again

"""The ledger row: what routing needs (license, exhaustion, reset) and what the owner compares agents by (verdict, counts,
    cost, context, the session to resume). A count or a cost the CLI did not report is ``null``, never 0."""

# the slot is in use for as long as this group lives, whatever happens to the runner

"""One boxed CLI launch through the license's adapter, with its own permission mode nested inside."""

# a license for an agent the factory does not know: the launch says so, the quota check stays quiet

# the quota reports of factory launches are written there

"""Licenses whose newest quota report shows a weekly window about to expire unused (today only Codex reports one)."""

"""The default routes with no ledger. Each call starts clean: a module-wide executor would carry one run's exhaustion into the next."""

"""An advisory agent (the reviewer) never stops the run: its failure is recorded as its output and the next check decides
    what to print. Waiting for quota still waits: nothing was tried yet."""

"""Tokens and cost of one launch in words; what the CLI did not report is said to be unknown, never left out."""

"""The output of an agent step stopped at its time limit with work in the slot. The step counts as finished so that the check
    after it judges that work: a change that is complete goes on, one that is not comes back with the check's reason. Nothing is
    published on this step's word, since an agent step's word never decided anything."""

"""True when git sees a change in the slot: something a check can judge."""

# the verdict still leads

"""The node's outcome once no other license will be tried. A failure says what the launch used before it ended."""

# the run was told to stop: what died was killed by us, and nothing is launched again

# Throttled with no window event (a 429, "usage limit reached"): a quota wait, not a failure that spends a try.

"""What ends the node before retry and the next license are considered: a throttle to wait out, or a run told to stop."""

"""Keep the terminal launch's measurements independent of how its verdict is presented."""

# Work that finished is kept, even when its last request closed the license.

# the CLI died or the API failed: one more launch of the same agent before the node fails

# an unreadable prompt or invalid tier fails before anything is launched

"""The executor for ``routes``. ``ledger`` is the usage file; without one, exhaustion is remembered for this process only."""

"""The prompt: the node's prompt file, the task, what the nodes it depends on said and what the last attempt failed on.

    Only ``depends_on`` outputs go in: a prompt that repeated every earlier output would grow with the workflow.
    """

# a node with ``role: advisory`` may fail without failing the run

"""The ``prompt`` executor (the one for a node of kind agent): one headless agent CLI run in the slot, through shelf's any-agent.

The node's ``prompt`` is a file in the workflow's folder (in the slot when the run has none). The task and the last failure are
appended to it, and the run may edit the slot. The run is ok when any-agent says it finished (``done``) and its result event was
seen; its answer text is the node's output.

Routing picks the license, model and effort (:mod:`yosefactory.routing`). Every launch is a row in the usage ledger. A launch the
vendor refused for an exhausted window moves the node to the next license; with none open the node asks the runner to wait.
A license bills usage credits only when its ``credits`` is on: otherwise the launch is stopped at the first report of one.
"""

## bootstrap.py

"""The digest of named input files (a missing one is empty bytes); the same value a ready marker records."""

"""Run the repo's ``just bootstrap`` in the leased slot unless it already ran for the same inputs; True when it ran.

    The slot is ready for as long as the digest of ``inputs`` (files in the slot, by default the lock file and the justfile)
    is the one recorded when bootstrap last succeeded; a change of either runs it again. A failure records nothing.
    """

"""How many slots the repo wants: its justfile variable ``yose_slots``, else one."""

"""The repo's bootstrap command failed in a slot; ``output`` is what it printed."""

"""Prepare a slot with the repo's own command: the repo knows how it is set up and how many slots it wants."""

## __init__.py

"""yosefactory v2."""

## agent.py

# the verdict leads; only the text is cut from its tail

# the error first: a dead CLI's "text" is the tail of its raw stream

# Exit 0 with no result event: the run ended before it answered, and what it printed is raw stream, not an answer.

"""A run that did not finish leads its output with the verdict (``refused``, ``denied``, ``limit``, ``credit``, ``budget``,
    ``login``, ``timeout``, ``stopped``, ``failed``), so a retry rule and a person can tell the cases apart by the first word."""

"""How much of the launch's usage is on record: ``complete`` (the CLI's own final figures), ``partial`` (the steps seen
    before the run was stopped or died) or ``unknown`` (nothing was reported). A stopped launch is never silent about it."""

# the plan window that ran out: its reset is when the license opens again

"""The ledger row: what routing needs (license, exhaustion, reset) and what the owner compares agents by (verdict, counts,
    cost, context, the session to resume). A count or a cost the CLI did not report is ``null``, never 0."""

# the slot is in use for as long as this group lives, whatever happens to the runner

"""One boxed CLI launch through the license's adapter, with its own permission mode nested inside."""

# a license for an agent the factory does not know: the launch says so, the quota check stays quiet

# the quota reports of factory launches are written there

"""Licenses whose newest quota report shows a weekly window about to expire unused (today only Codex reports one)."""

"""The default routes with no ledger. Each call starts clean: a module-wide executor would carry one run's exhaustion into the next."""

"""An advisory agent (the reviewer) never stops the run: its failure is recorded as its output and the next check decides
    what to print. Waiting for quota still waits: nothing was tried yet."""

"""Tokens and cost of one launch in words; what the CLI did not report is said to be unknown, never left out."""

"""The output of an agent step stopped at its time limit with work in the slot. The step counts as finished so that the check
    after it judges that work: a change that is complete goes on, one that is not comes back with the check's reason. Nothing is
    published on this step's word, since an agent step's word never decided anything."""

"""True when git sees a change in the slot: something a check can judge."""

# the verdict still leads

"""The node's outcome once no other license will be tried. A failure says what the launch used before it ended."""

# the run was told to stop: what died was killed by us, and nothing is launched again

# Throttled with no window event (a 429, "usage limit reached"): a quota wait, not a failure that spends a try.

"""What ends the node before retry and the next license are considered: a throttle to wait out, or a run told to stop."""

"""Keep the terminal launch's measurements independent of how its verdict is presented."""

# Work that finished is kept, even when its last request closed the license.

# the CLI died or the API failed: one more launch of the same agent before the node fails

# an unreadable prompt or invalid tier fails before anything is launched

"""The executor for ``routes``. ``ledger`` is the usage file; without one, exhaustion is remembered for this process only."""

"""The prompt: the node's prompt file, the task, what the nodes it depends on said and what the last attempt failed on.

    Only ``depends_on`` outputs go in: a prompt that repeated every earlier output would grow with the workflow.
    """

# a node with ``role: advisory`` may fail without failing the run

"""The ``prompt`` executor (the one for a node of kind agent): one headless agent CLI run in the slot, through shelf's any-agent.

The node's ``prompt`` is a file in the workflow's folder (in the slot when the run has none). The task and the last failure are
appended to it, and the run may edit the slot. The run is ok when any-agent says it finished (``done``) and its result event was
seen; its answer text is the node's output.

Routing picks the license, model and effort (:mod:`yosefactory.routing`). Every launch is a row in the usage ledger. A launch the
vendor refused for an exhausted window moves the node to the next license; with none open the node asks the runner to wait.
A license bills usage credits only when its ``credits`` is on: otherwise the launch is stopped at the first report of one.
"""

## bootstrap.py

"""The digest of named input files (a missing one is empty bytes); the same value a ready marker records."""

"""Run the repo's ``just bootstrap`` in the leased slot unless it already ran for the same inputs; True when it ran.

    The slot is ready for as long as the digest of ``inputs`` (files in the slot, by default the lock file and the justfile)
    is the one recorded when bootstrap last succeeded; a change of either runs it again. A failure records nothing.
    """

"""How many slots the repo wants: its justfile variable ``yose_slots``, else one."""

"""The repo's bootstrap command failed in a slot; ``output`` is what it printed."""

"""Prepare a slot with the repo's own command: the repo knows how it is set up and how many slots it wants."""

## case.py

# an explicit rerun is unsaved until it finishes, the old result stays

# a death between moving the checkout and its marker must not skip bootstrap

"""Retain unfinished work, then mark ownership before any checkout or bootstrap can fail."""

"""Take back this trial's checkout, or refuse if another trial has taken the slot since."""

"""Nothing was saved."""

"""Nothing to save: no other run takes a trial's checkout while it waits."""

"""Nothing to park: a trial's checkout is its own and is collected from where it is."""

"""Restore the case; ``base`` must be the case's own commit, anything else is a caller bug."""

"""What ``run_plan`` needs of a pool (``acquire`` and ``reacquire``), served by one case's isolated checkouts for one trial."""

"""Write what a trial's run returned next to its trial record."""

"""The run id of trial ``number``: its own journal key, so a re-run never collides with an earlier trial's entries."""

"""Keep an explicit trial's number reserved, including when resuming or re-running it."""

"""Reserve the next trial number atomically; a failed start or deleted record never releases it.

    Permanent ``NNN.reserve`` files also cover starts that die before writing their trial record. Existing records and results
    count too, so cases captured before reservations were introduced keep their numbering.
    """

# untracked output goes, ignored files (installed packages) stay

"""Make ``path`` a repository with exactly the case's commit (and its ancestors) checked out, no other ref, no reflog."""

"""Lease this case's own checkout, put it on the case's commit and prepare it; ``DriftError`` (lease released) if it differs.

    A trial's checkout is a separate repository holding only the case's commit and what led to it, never a worktree of ``repo``: a
    worktree shares branches and objects with the real repository, so an agent could read other trials' work or the later solution.
    The checkout is kept between trials of the same case so installed packages stay; ignored files are not part of the check (the
    environment is pinned by the digest of the bootstrap inputs). Only a checkout with a saved result is reset in place. An
    unfinished checkout is moved under ``kept`` before the slot is reused; its files and repository remain available for collection.
    """

"""Read a captured case back; the ``root`` is the folder ``capture`` wrote under."""

"""Freeze ``ref`` (resolved to a full commit id), ``task`` and the bootstrap inputs at that commit; the id is their digest."""

"""The slot does not match the frozen case; ``what`` names the difference."""

# checkouts a case keeps; a trial takes the first free one

"""A case: one frozen task that can run again from the same commit, the same task text and the same prepared environment.

An experiment compares workflows on the same case, so a run must start from an identical place. ``capture`` freezes the inputs once
(commit, task text, a digest of the files the repo's bootstrap reads) and writes them under ``<repo>/.yose/cases``. ``restore`` leases
a slot, puts it on the commit, refuses it when the environment inputs differ from the frozen ones, prepares it, and writes a numbered
trial record. What a case cannot freeze is the hosted model: trials record that, they do not promise it.
"""

## executors.py

# the checks' receipts, from the journal

# one pass: text put in is never filled again

"""Run the node's ``argv`` in the slot with the ``tool`` environment; ``{task}``, ``{slot}``, ``{run}`` and ``{home}`` are filled in.

    ``{home}`` is the workflow's folder (the slot when the run has none): where a workflow keeps its check scripts.

    A node whose argv is ``just check`` or ``uv run just check`` is the repo's gate: it runs as blueprint's gate.
    A failure carries each failed step's
    log tail, with the ``check`` environment. Any other command is the workflow's own step: it is ok when it
    exits 0, and its output (last 4000 characters) is the node's output. A command that runs past the node's ``timeout_s`` or
    cannot be started is a failed node, never an exception out of the run.
    """

# both mean the gate, which runs `verify.GATE`

"""Executors the runner can use today: a shell command in the slot. A gate node runs through blueprint and is read from its summary."""

## flow.py

"""Nodes to revisit after a retry, including checks of shared slot files.

    Shell and named steps can judge the slot without consuming a dependency output (the shipped scope/proof/review scripts
    do this). Keep their existing rerun behaviour, as well as agents with an explicit role. Only unrelated plain work agents
    are reusable. Once the run has failed, ordinary nodes cannot run again, so their outputs and branch decisions stay valid.
    """

## git_view.py

"""Only index, HEAD, HEAD's reflog and explicit shared grants reach the host; other admin writes are disposable."""

"""An ordinary checkout's writable admin view must not make its whole common directory writable."""

## place.py

"""The ``--settings`` JSON a Claude Code run gets in this place; empty when direct and not protected (it runs as the user set it up).

    Sandboxed or protected: its shell commands run in Claude Code's own sandbox, and a run fails when the sandbox cannot start.
    Protected adds the deny list: sandboxed commands cannot read it (``sandbox.filesystem.denyRead``), Claude's file tools are
    denied it (``Read`` rules) and reads outside the slot are blocked. A protected run cannot ask for an unsandboxed retry.
    """

"""The environment a ``role`` (``agent``, ``check`` or ``tool``) starts with: only its listed names of ``ambient``."""

# command may return pays on each turn after it; auto memory is the owner's personal notes, not the task's context.

# agents ignore them). A long test log in one tool result is re-read from the cache on every later turn, so the cap on what a

# Cost settings every agent launch gets unless the owner's own environment already sets them (Claude Code reads them; other

"""The place ``repo`` sets at git ``ref`` (never the slot's working files); a ref without the file means ``direct``.

    A ref that does not resolve is a :class:`PlaceError`, not ``direct``: only a file that is really absent is a default.
    """

"""The place a ``yose.toml`` names; a file without ``[run] where`` means ``direct``."""

"""The default list plus the project's own, without repeats."""

"""The project's place setting is unreadable or unknown, or the ref it is read from does not exist; nothing was started."""

# step, not something the agent does.

# agent: its login (Claude Code's folder or headless token, Codex's folder), and no ssh agent: publishing is a workflow

# tool: repository steps; repo_box.run additionally strips the SSH agent. Publishing is a factory Python step.

# check: no credential variable, no ssh agent, and git without the user's config, so no credential helper answers it.

# Personal places an agent has no business reading. One list for every agent; ``deny`` in yose.toml adds to it.

"""Where a project's agents and checks run, and what environment each of them is given.

The project says where in ``yose.toml`` at its root::

    [run]
    where = "direct"   # CLI permission mode (the default); or "sandbox"
    protect = false    # true: also apply Claude Code's tool-level deny rules
    deny = []          # additional paths hidden from the whole agent process

Every factory agent CLI, including its file tools, runs inside shelf's any-sandbox. HOME is hidden except for the slot,
the launching harness's own login/config entries, the folder its transcript goes to and read-only tool installs. The git
common directory is read-only. The agent can read its own model login. ``sandbox`` additionally enables the CLI's own
sandbox; it is nested inside the process box and cannot relax it. If the host cannot enforce the process box, the node
is refused before launch.

Gate, tool, install and other repository commands use the stricter repo_box.run boundary without logins. macOS is untried.
Each role gets an allow-listed environment, never the
caller's whole one. The place setting is read from a git ref, never from the slot: a run cannot loosen it for itself.
"""

## prior.py

# no verdict is a failed node with the cause, never an exception out of the run

# the verdict in the run's own record, so a reader of the events sees why a red gate ended the run

"""The repository's own gate (``just check`` through blueprint) on the slot: each failed step's log tail is the failure."""

"""The node's outcome for a gate that is not green, given what the base commit's gate reported (``None``: not known)."""

"""Run the gate on ``commit`` in a checkout of its own and return what each failed step reported; ``{}`` for a green gate.

    ``None`` when it could not be told: the checkout, its install or the gate itself did not run.
    """

"""What a step's log reports: the failing tests it names, else its lines with the checkout's path and timings taken out."""

# this process's memory only: a file would be the agent's to rewrite

#: What each failed step of the base commit's gate reported; ``None`` for a step whose log could not be read.

"""The repository's gate as a run's step, and the question a red gate raises before the agent is sent back: was it red already?

A gate that fails is run once more on the untouched base commit (the commit the runner recorded at its first lease), in a checkout
of its own. A failed step counts as "already failing" only when the same step fails there and everything it reports in the
slot is reported there too: the same failing tests where the log names tests, else the same lines. When every failed step is
like that, the agent cannot fix it and is not sent back: the node fails for good with "the repository was already failing"
and the list. A red gate is never turned green here, so nothing is published on it.

Anything that cannot be told (no base commit on record, the base checkout or its install fails, a step with no readable log,
a step that was not judged) is read as "not already failing": the run goes on as it did before.
"""

## publish.py

# what a shell step records, so a watcher still sees the publication

"""Publish takes only run, journaled receipts, plain report data and the node's workflow/base/no-gate arguments."""

# local remotes, used by offline publication tests

# not resolved: a version manager's shim is a link that acts by the name it is called

"""Only factory-authored reasons are safe to return; subprocess output may contain credentials."""

"""Publish journaled commits without executing a slot's configuration or scripts."""

## verify.py

# absolute paths stay as they are

# gate-runner truncates its start to whole seconds

"""Run the gate in ``repo`` and return the result blueprint recorded for that run.

    Protected paths changed since the trusted ``base`` block the gate before any checkout code runs. The caller must supply
    the run's starting commit when agents can commit; the bare-call default only checks changes since HEAD.

    A run needs a changed ``summary.json`` whose ``started`` is not before this gate (to whole seconds).
    Older test producers without ``started`` use only the changed-mtime check. Green needs exit 0 (``check-extra`` runs
    after the summary). What the gate prints is captured,
    never passed to this process's stdout (the MCP stream, the command line's JSON). A gate with no new result, one that
    ran past ``timeout`` seconds (its process group is killed), or one that ran while HEAD or a changed or untracked file
    moved is a :class:`VerifyError` naming the cause. ``spawn`` replaces the real gate command in tests;
    ``slot`` notes the gate as a writer of that slot while it runs.

    A step's log is kept only when it is a regular file inside the gate's own folder. The gate gets the ``check``
    environment (no credentials, no ssh agent), not the caller's.
    """

# Include ignored files, pruning installed dependencies and the pool's nested checkouts before walking them.

"""What a gate run is a verdict on: HEAD and the content of every file that differs from it, untracked ones included."""

"""The step with its log kept only when it is a regular file, not a link, inside ``folder``: the gate's own code names the log,
    and what is read from it goes into prompts and reports."""

"""git as the factory runs it in a checkout an agent wrote in: no hook and no fsmonitor from that checkout's config."""

"""What a gate that is not green tells the next attempt; empty only for a green gate.

    The first line names the verdict and every failed step, so a reader that keeps only the start still knows what failed.
    Then each failed step with why and the tail of its log, at most ``lines`` lines and ``chars`` characters each. A red gate
    with no failed step (interrupted, busy, killed, stopped early) gets the tail of the gate's own output instead.
    """

"""Parse a gate ``summary.json``; anything missing or mistyped is a :class:`VerifyError`, never a guess."""

"""Steps that neither passed nor failed: running, pending or stopped when the gate ended."""

# gate-runner writes FAIL

"""At least one step passed. A gate whose every step was skipped checked nothing, so it is never green."""

"""Green needs an ok summary, at least one step that really passed (all skipped is not green), every step passed or
        skipped, and exit 0 (``check-extra`` runs after the summarized steps).
        A step left running, pending or stopped judged nothing, so it is not green."""

"""The gate left no readable result for this run; ``output`` is the tail of what the gate itself printed."""

"""Verification: run the repo's gate through blueprint (`just check`) and read the result it leaves, instead of running tests here."""

## case.py record descriptions

"""One start of a case: its number, the slot it ran in and whether bootstrap had to run to prepare it."""

"""The frozen inputs of one task: ``base`` is a full commit id, ``env`` the digest of the bootstrap input files at that commit."""

## place.py record descriptions

"""``install`` is the command that makes a fresh checkout ready to work in; empty means the factory picks one (``steps.install``)."""

## verify.py record descriptions

"""One gate run as blueprint recorded it: ``state`` is its verdict, ``steps`` are in the order blueprint listed them.

    ``exit_code`` is the gate command's own; a summary read without it is never green. ``output`` is the tail of what the
    gate printed, kept for a red gate that names no failed step.
    """

## Slot lifecycle callback parameters

The Slots protocol marks positional lifecycle inputs positional-only, matching every caller. CasePool ignores parking inputs and the requested base: a trial retains its frozen case. Its keyword-only label and all callback bodies are unchanged.


Step 4 preserved reasons:

repo_box.py:1: """The factory's repository-code policy, shared by synchronous and diagnostic launches."""

repo_box.py:38: """Match gate_runner.gate_lease.default_root before replacing XDG_CACHE_HOME."""

repo_box.py:194: """Remove a placeholder only while it is still what this launch made: git on the host may have put a real file there."""

repo_box.py:228: """blueprint keeps unit coverage data in the shared git dir and trusts it on the next gate. A sandboxed gate gets a
    folder of the factory's own in that place, so repository code never writes what the owner's gate reads."""

repo_box.py:242: """A live database drops temporary files while it is copied: one that is already gone is not part of the copy."""

repo_box.py:249: """The repository's issue tracker as a copy thrown away afterwards: a gate may read it (``beads-lint``), and repository
    code may not write it, since the factory takes its tickets from it."""

repo_box.py:273: """Prepare one enforced launch, retaining its metadata pins until the child and its descendants stop."""

repo_box.py:349: """Enforcement failure is a failed command with its reason, never an unboxed retry."""

repo_box.py:32: # noqa: S108 - a private tmpfs created in the child namespace

repo_box.py:33: # noqa: S108 - the host directory is never bound writable

repo_box.py:130: # Git prunes empty ref/reflog directories even for an absent ref; mount sources must survive until launch.

repo_box.py:196: # gone, or a folder that now has something in it

repo_box.py:218: # bwrap otherwise creates empty host destinations: Git needs a valid commondir

repo_box.py:219: # while its child runs, even when the original file was absent.

repo_box.py:295: # both die with the child

repo_box.py:328: # The final tool binds must not undo any-sandbox's dotenv masks.

## `loop.findings`

Only the loop files tickets, never an agent. Text comes from fixed templates and known facts (counts, step names, ticket ids
reduced to plain tokens). An agent's note is cleaned, shortened, quoted and marked untrusted; it is withheld if it repeats the
ticket's own words. Filed tickets carry `factory-found`, never the label the loop reads, so the factory cannot take its own
filing until a person adds that label. Limits live in the loop's store, so a restart cannot lift them: three a run, ten new a day
(three of them agent-reported), one note a day per ticket, a closed ticket regenerates at most once a week. A damaged stored
value reads as "limit reached". Filing failures never reach the loop. `[findings] enabled = false` on the base branch turns it
off; unreadable settings also turn it off. Agent notes are read from `.yose/loop/runs/<run>/agent-findings.json`; nothing writes
that file yet.
