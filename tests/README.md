# Test context

Fixture assumptions and recovery boundaries that individual assertions do not explain.

## conftest.py

Git hooks export repository selectors before pytest imports test modules and captures their environments. Clear those selectors first so temporary repositories are addressed correctly.

The shaped-record and second-reading fixtures accept dotted edit paths such as `tickets.0.title`; `...` removes a key.

## test_events.py and test_flow.py

The fake agent uses no model or network. In workflow tests it writes a failing test for reproduction, then a fix and report; without a reproduction step, the fix includes the test. A workflow's version must account for scripts it can source indirectly: `route.sh` may source an otherwise unnamed `lib.sh`. Shipped workflows ask the project how to install, so the fixture needs no install recipe.

## test_first_run.py and test_resume.py

The interruption kills the run mid-node. Completed journaled stages must survive a restart; an interrupted stage runs again. A fenced writer must leave no journal entry.

## test_land.py

Fake GitHub writes `refs/pull/N/head` beside the bare origin; a head contained in its base reads as closed, matching GitHub's merged state.

The gate accepts numeric `.n` files only while their sum is below ten. Changes can pass separately and fail together: starting at one, additions of five and four each pass, but their combination fails. In the ordered batch with `a=1`, `p=4`, `q=4`, `r=1`, the first three total nine; `r` is the first merge to make the gate red.

Permission must come from the target, not the proposed change. The forged-policy scenario supplies an enabled policy in an unpushed commit and makes Git report that commit as the target tip; this tests the trust boundary rather than an ordinary policy edit.

## test_learn.py

The histories deliberately mislead the learner. A cause falling from 60% to 10% in both treatment and control groups is a before-and-after trap, not evidence that the rule helped. A rule that kills three of fifteen tasks before lint may reduce lint hits while harming outcomes; counting lint failures alone would falsely call it a win.

## test_loop.py

The launcher starts no processes; the clock advances explicitly. Ten hours exceeds the tracker's fifteen-minute lease. Recorded progress resets the silence clock, while a missing process establishes a crash.

Owner actions are indexed by run identity. An action remains pending until the launched run confirms it, even if successive launches die first. Lease expiry alone does not imply that another holder took the task.

## test_loop_kill.py

The fake agent runs in its own session, so killing its runner can leave it alive. Killing only the loop must leave runs available for adoption; a simulated power cut kills the loop and runs without a chance to journal, and counts as a dead launch.

Live run PIDs come from the holders of run leases. The orphan scenario waits for agent registration: an agent orphaned before registration could otherwise escape discovery. Seeded random crash timings preserve reproducibility.

## test_onboard_measure.py

A baseline's known failure may remain acceptable, but a new failure must not. A command that dies before running tests names no failing test and cannot qualify as “only the old failures.” Conversely, an intermittent named test failure is flakiness rather than an infrastructure blocker.

The fixtures distinguish a gate dying in lint from a separate pytest probe that runs tests. They also cover `make test` selecting only changed files and doing nothing on a clean tree, while the pytest probe runs the full suite.

## test_review.py

The packet spans committed changes, working-tree edits and untracked files. Execution goes through the app's Python executor registration.

## test_serve_hooks.py and test_serve_model.py

A stop can arrive after a runner dies or while a node finishes without creating a child process. The watcher must still observe it. An owner question releases the slot lease, so waiting does not mean that a runner is holding capacity.

A resumed run need not write a new slot entry; another run may have used that slot in between. UI intents describe requests until the runner applies them. Landing holds have no approval intent that bypasses the hold. Historical baselines must not mix workflow versions, and preflight warnings may belong to no run.

## test_serve_web.py

DNS rebinding lets the page's own hostname reach the local server socket. Form requests cover what browsers can send without a preflight. Answering a waiting run may relaunch it: the previous runner released its lease.

## test_shape_gate.py and test_shape_review.py

The decision-priority fixture makes D3 gate two tickets, D2/D4/D5 gate one each, and T5 wait for none. Source verification must preserve raw bytes: text-mode reading would normalize CRLF and change the digest. A review of an older record must not silently apply after the record changes.

## test_waiting.py

Saved work includes a branch commit, working-tree edit, untracked file and ignored installed dependencies. Restoration must work in a different slot. The recovery boundary includes death after restoration but before recording the slot, requiring the next start to restore again.

## test_writers.py

The macOS samples preserve real output conventions: `ps -o lstart=` pads the day, and `sysctl -n kern.boottime` returns a struct and date. macOS has no `/proc`. A reader may have a different environment from the runner that recorded a child; missing `/usr/sbin` from PATH previously prevented boot discovery.

Failure to identify the current boot means the process may still be alive. It must neither discard a row written by a runner that knew the boot nor cache that failed lookup permanently.

## test_app.py and test_trial_numbers.py

A repository with slots is writable by agents, so the lander refuses it. Trial identities are reserved before work begins, including attempts that never write a trial record; missing records must not release those identities for reuse.

## test_watch.py

An agent may run many times, but only gate failures count against the gate's retry allowance. One failed test command during normal agent work is not itself a failure streak. A model's own context window closes that model, not the whole license. Stall interpretation belongs to the read model rather than these warning events.

## fakes/unity and test_unity_confirm.py

`FAKE_UNITY` selects the scenario (default `ok`); `FAKE_UNITY_SLEEP` controls lock duration. The fake never clears a stale lock: whether real Unity does so remains a question for the Mac confirmation script.

## Assessment tests

The assessment cases record the original findings; some are now fixed, while strict xfails retain open findings. Agent fixtures put fake Claude first on PATH and use no model, network or paid run. Launches record argv, stdin and environment. Repository fixtures commit prompts and prepare a real slot; slot assessment clones have a real origin with default branch `main`.

### test_assess_agent.py

Costs, token counts (including cache reads), turns and session IDs must survive into outcomes, including partial usage before a timeout. A run budget is shared across attempts: a 0.5 budget and two retries must not authorize 1.5. Workflow default budgets must reach the CLI.

Exit zero without a result, a truncated stream, an error subtype, or refused tools must not silently become success. Retries must resume the earlier session; assigning the session at launch lets a dead run's transcript be found. Reviewer prompts must come from trusted repo files rather than edits in the slot. Absolute and parent-traversing prompt paths must be refused; missing prompts must fail a node without preventing final nodes. Silent retry failures still need feedback, truncated dependency output needs a truncation marker, stderr failure reasons must survive stdout, and failed outcomes must not feed raw stream JSON into retries.

The workflow default `tier:mid` needs resolution before `--model`. Headless login, proxy and CA settings must reach workers; API-key authentication is a separate case. Implementers need no push rights because push has its own shell node, so the operator's SSH agent must not be inherited. `/tmp/agent.sock` is a name only, nothing is opened. Worker tool guards must protect `.git`, the justfile and pushes; reviewers must lack Edit and Write. The detached-child timeout fixture uses Python to create a session: macOS has no `setsid` command, which previously meant the child never started.

### test_assess_gate.py

A gate may end interrupted, busy, or killed with no FAIL step. Busy gates plan no step; SIGKILL/OOM can leave `running`; fail-fast can leave steps unjudged. Empty failure reports remove the next prompt's repair section and look like the same failure. Failures in gate-start or beads-lint happen before steps and may leave no summary. A gate formatting tracked files must return useful feedback, including the changed filename; snapshots must also see untracked files left by agents.

Mtime alone cannot distinguish this gate's summary from another gate finishing meanwhile. The stale-summary fixture has our gate exit 2 before steps while an hour-old gate finishes. The producer chooses the log folder from `GATE_LOG_ROOT`. An unknown exit code, empty steps, all-skipped steps, or stop/running/pending statuses prove no success. Gate output must not corrupt MCP JSON-RPC or CLI JSON on stdout. Timeout and environment limits must also apply to gates, and gate handling must not depend solely on argv being exactly `just check`.

Forty lines do not bound a single minified line; character caps must retain every failed step's identity. Relative log paths belong to the repo. Invalid UTF-8, missing executables and timeouts must become failed nodes with feedback, not uncaught exceptions; timeout feedback includes output printed before the limit and must stop the whole process tree. Refusing a task value with shell syntax is as acceptable as passing it safely as data.

### test_assess_loop.py

The scripted executor consumes per-node answers: empty text succeeds, other text fails, `die` raises, `silent` fails without output, and exhausted answers succeed. Each gate owns its retries rather than spending them on visits caused by another gate. A pass clears repeated-failure history. Executor exceptions must still produce a result, journal entry and final nodes.

Resume identity must include the task and workflow. Refusal is acceptable when identities or slot state disagree; replaying completed work on a tree another run reset is unsafe. A failed run must be retryable rather than replaying terminal failure forever. Final nodes need the failed node's report and run status; callers need the failure report too. Retrying a final node must retain outputs of skipped nodes. Retrying one dependency must not rerun unrelated nodes and waste model calls. Empty failure output must still tell the agent it is retrying.

A blocking executor must leave the event loop available for MCP; the ticker expects at least five of roughly thirty possible ticks during 0.3 seconds. Run IDs need validation because `{run}` enters `bash -c` and branch names in the first workflow.

### test_assess_slots.py

A run may die after commit but before push with a clean tree. Releasing its slot must preserve that unpushed commit rather than reset its branch to main; fresh leases must not stay on the prior run's branch. Resume must refuse a slot another run reset instead of replaying a completed change whose file is gone.

Killing only the parent, as OOM does, can leave a live writer. That slot must remain unavailable until the run's own resume stops its orphan. Supervisor SIGTERM must stop the whole node tree. A second start of a live run ID must refuse before taking the fence, which previously killed the first run with FencedError after its node ran.

A failed reset must release the lease rather than hold it until the MCP process exits. A host with `just` reachable only through `uv run just` needs a one-slot fallback. Runs must bootstrap slots before nodes. Failed dirty work must be set aside without loss so later runs retain capacity; restarting the failed ID must execute the failed node.

Setup must honor non-main bases and work offline on resume or a local base with best-effort fetching. Concurrent first starts wait for all processes to finish importing before release together. Missing slot recovery must remove only the factory's stale checkout record, leaving unrelated missing checkouts alone. Git records canonical paths: macOS `/tmp` links to `/private/tmp`, so a repository reached through a link needs the same recovery.

## test_hardening.py

Gate tests can replace their logs with links to arbitrary files; reports flow into prompts and comments, so logs outside the gate folder and links must not be read. The planted fsmonitor command and reference-transaction hook live in the shared git directory. Plain git first proves the plant executes; factory operations must then leave its marker absent. The first workflow embeds `{run}` in `bash -c`, explaining run-ID refusal. Refusals must remain readable results for callers.

## test_loop_procs.py

Launch results belong to their launch: launch one's result is not launch two's, and new launches start without a result. Two loop instances model recovery after one dies, including a successor that has not looked first. Either observer can read the surviving launch's result. The stop fixture creates a separate session, as any-agent does, and ignores the polite signal. Looking records descendants; another loop must discover those notes, while the starter reaps its child.

## Workflow tests

These use the real runner, slots, check scripts and git with a fake agent, without a model or network. Fake Claude supplies `prompt` and `again` (retry); shape moves receive records bound to their names as JSON text. An agent's own word never ends a run: a check it cannot edit follows. The bugfix fixture's first repair passes reproduction but breaks another test.

Investigation fixture line 6 is `return a * 2`; `return a - b` is four lines earlier. Refactor preservation only proves behavior covered by tests, leaving an intentional untested-bug blind spot. Shape assertions account for `World.git` stripping the last newline from `git show`; the gate already matched stored bytes to the digest. The owner's second reading is distinct from the gate: an agent can tidy a message and recompute its digest so that the gate alone would accept the forged record.

## test_integ_land.py safety reasons

- Attempts to break landing. Each test states what SHOULD hold and fails on the current code (fakes only: a local bare origin).

- The policy is read with ``git show <tip>:yose.toml`` in the repository the slots share. A slot is a worktree of it, so an     agent can run ``git replace``: the target's tip then reads as a commit of the agent's making, with ``enabled = true``.

- the owner never enabled landing

- what an agent can do from its slot, with no push right and no network: twins of the tip and of its own head that carry

- an enabling policy, put in their place by replace refs, so the change between them still looks like one small file

- ``origin`` is whatever the shared ``.git/config`` says. An agent points fetches at a repository of its own (whose main is     the real main plus a commit that enables landing) and leaves pushes on the real one: the lander reads the policy from the     agent's copy and fast-forwards the real main onto it.

- the agent's two lines in the config every worktree shares:

- The real ``GhCli`` over a fake ``gh``: answers the pull request, its reviews, and takes any write.

- ``refs/pull/N/head`` exists for a stranger's fork too; nothing reads ``head.repo`` or the author.

- what agents are told

- what judges a run (the frozen-path check itself)

- which checks run at all

- what the operating agent is told about landing

- Held by the landing policy's own list (``land_policy.FACTORY``), which no ``yose.toml`` can shorten.

- A change that empties PATTERNS, with test_land.py edited line for line to agree, is an ordinary change today.

- Only a test that got shorter is held. The gate is the tests, so the change picks its own judge.

- protected.py says the list is shared with the workflows' frozen-path check; the workflows carry their own, shorter one.

- ``_mark`` forgives GitHubError only. ``gh`` gone, undecodable output or a full disk after the push: main has moved and     ``.yose/land.jsonl`` says nothing.

- the merge happened

- Undo knows "a commit this factory landed" by a line in its message. The agent writes that line in its own commit.

- not a landing's merge commit: a commit inside the pull request

- An MCP client decides whether to ask a person from these hints. A push to main is declared harmless and repeatable.

- ``GH_REPO`` / ``GH_HOST`` in the environment make ``gh api repos/{owner}/{repo}/...`` answer for another repository, and     the lander's git gets one environment while its ``gh`` gets another.


## End-to-end fixture and safety reasons

"""The whole path through the real command line: ``python -m yosefactory run`` on a throwaway repo with an on-disk ``origin``.

Nothing here reaches a model or a network: ``claude``, ``codex``, ``gh``, ``just`` and ``uv`` are fakes first on PATH.
The fake ``uv run just check`` stands in for blueprint's gate-runner (it runs pytest and writes ``summary.json`` under the
git dir); the fake ``claude`` reads the prompt on stdin, makes a small real edit by prompt kind and prints stream-json.
Knobs are files in ``<world>/ctl`` because every child gets an allow-listed environment.

The plain tests guard what works today (both workflows end in a draft PR). The strict xfails are open findings of the
end-to-end assessment: what an operator or a supervising agent of an unattended run meets.
"""

"""Start a run and go on; with ``keep`` what it prints is kept for ``communicate``, so a failure shows both sides."""

"""Reap every runner this world started, then stop what is still running in (or was started from) this world's folder."""

"""The agent rows of the ledger; gate and run rows are left out."""

"""The processes whose folder is inside ``root`` or whose command line names it: only this test's world can have started them."""

"""What a supervisor needs from a refusal: no traceback, no 'internal error', and the reason where it reads results."""

"""The pool's setup lock, held by the test: every start of a run in this world stops just before it touches git."""

"""Forced, not timed: the first start holds the run and waits to set up; the second arrives while it waits."""

"""Both starts wait at the setup lock and are let go together: neither meets the other's git lock, each gets a slot."""

"""A supervisor (cron, a shell ``&&``, an agent reading the exit status) takes exit 0 as success: no PR was opened."""

"""The result names the node and nothing else: the reason is only in the journal (the event file has no output of an agent node)."""

"""One transient crash of the CLI (a dropped connection, a 529) ends the whole run: agent nodes have no retry of their own."""

"""On a headless host ``gh`` is signed in by ``GH_TOKEN``; the ``tool`` environment drops it, so publish fails after the push."""

"""Every shell node writes a ``tool`` event with its output; the gate, the one a watcher most needs, writes none."""

"""A supervising agent sees ``internal error; trace_id=...`` for every refusal; the reason is on the server's stderr only."""

"""``workflows/README.md`` and both skills say ``yose run ...``; the package installs no ``yose`` command."""

# What works today: kept green so a later change that breaks the whole path is seen.

# the event file and the ledger agree

# two red gates in the slot, and the one run on the untouched base after the first of them

# install and seal come from the journal

# one ran to the end, the other was told the run is going

# the first has the run's lock and waits for the setup lock the test holds

# Open findings.

## test_assess_agent.py

What a failed run returns (and a retry is fed) is words, not up to 2000 characters of stream-json events.

## Assessment loop retry

# reflection now sees the recovered check output

## test_agent.py

# stopped at the report, not at the end of the turn

# a new process reads the ledger

# the state leads; it is not sliced off by the tail cut

# a reset the ledger believes: within a plan window from now

"""The agent executor against a fake ``claude`` on PATH: real any-agent parsing, no model, no network."""

## test_assess_gate.py

"""A skipped step judged nothing: if all are skipped, no check ran and the work was never tested."""

"""{task} is pasted into `bash -c` text when a workflow writes it there: the task's content runs as shell."""

"""A missing executable (just, gh, bd on a new box) raises FileNotFoundError instead of failing the node with a message."""

"""Only the direct child is killed at the timeout: what it started keeps running in the slot the next attempt works in."""

# what it printed before the limit is the feedback

"""subprocess.TimeoutExpired is not caught: a slow install or push ends the whole run with a traceback and no journal entry."""

"""text=True decodes strictly: one Latin-1 byte in a tool's output raises UnicodeDecodeError out of the run."""

# --- the shell executor ------------------------------------------------------------------------------------------------------

"""The log path comes from the summary and is opened as given: relative to wherever the factory process happens to run."""

# the default (capped) mode

"""The runner keeps the last 4000 characters of the report: with two failed steps the first one's name and log are cut away."""

"""40 lines but no character bound: one long line (minified output, a data dump) goes whole into the journal and the prompt."""

# --- the failure report ------------------------------------------------------------------------------------------------------

"""Both spellings of the gate go to the factory's gate, which runs `verify.GATE` on the slot and on the base commit."""

# a gate writes nothing outside its checkout and gate folders

"""A shell node and the agent get an allowlisted environment; the gate (repo-controlled recipes) inherits every secret."""

"""node.timeout_s is ignored for a gate: a gate queued behind another (no `--wait`) holds the run and the slot for good."""

"""stdout is the MCP server's JSON-RPC stream and the CLI's JSON result: the gate's own output must not go there."""

# --- the gate process itself -------------------------------------------------------------------------------------------------

# nobody saw the exit code: check-extra is unknown

"""exit_code None counts as exit 0, and a summary with no steps counts as verified."""

"""Only `fail` is read as not-green; gate-runner also writes stop, running and pending, none of which is a pass."""

"""The real gate's allowlisted environment drops GATE_LOG_ROOT; both sides use the worktree's git folder."""

# our gate died before `steps` (exit 2, no summary of its own); a gate started an hour ago finishes meanwhile

"""A newly written summary from an earlier run cannot supply this gate's verdict."""

# untracked, as an agent leaves it

"""New source files an agent added are untracked: `git diff HEAD` does not see them, so the snapshot must."""

# --- green or red for something that was not this gate, on this tree --------------------------------------------------------------

# the next attempt needs to know which file moved

"""A repo gate that formats or regenerates a tracked file must come back as feedback, not as a traceback that ends the run."""

"""`just check` runs gate-start and beads-lint before `steps`: a failure there leaves no summary and must fail the node, not raise."""

# --fail-fast / GATE_FAIL_FAST: not judged

"""Outcome(ok=False, output="") drops the 'previous attempt failed' section of the next prompt and reads as 'same failure'."""

# SIGKILL or OOM: the last summary written says `running`

# a busy gate never plans a step

"""gate-runner ends `interrupted`, `busy` or (killed) `running` with no FAIL step: the report must not be empty."""

# --- a red gate the next attempt cannot act on -------------------------------------------------------------------------------

"""Make the gate command a shell script, so the real ``_spawn`` runs it."""

"""Assessment of the gate and the shell executor: each test states what SHOULD hold and fails on the code as merged."""

## test_assess_slots.py

# named the way git names it

"""macOS: /tmp is a link to /private/tmp, and git records the real path of a checkout."""

# missing too, but not the factory's to clear

"""``.yose`` deleted by hand: git still lists the slot, and refuses to add it again until that one record is dropped."""

# let every process finish importing, then start them together

"""Two `yose run` processes started together on a fresh repo both come up: making the slots is safe to do twice at once."""

# --- 9. two first starts race on making the slots ---

# today: CalledProcessError before the journal is read

"""A resume (or a run on a local base) works while origin is unreachable: the fetch is best effort."""

# today: git fetch origin main fails

"""A repo whose default branch is not `main` can run with `base=origin/trunk`."""

# --- 8. _setup ---

# today: failed again with no node executed

"""`run it again with the same run_id` after a failure retries the failed node; it does not read the failure back forever."""

# nothing the failed run left is lost

# before: NoFreeSlotError, for every later run, until a person cleaned slot-1

"""After a run fails with its edits in the slot, the next run still gets a slot (the failed work is set aside, not left in the way)."""

# --- 7. a failed run halts a one-slot factory, and its run id can never run again ---

# today: prepare is never called from the run path

"""`yose run` prepares the leased slot with the repo's `just bootstrap` (bootstrap.prepare) before the first node."""

"""A machine where `just` is only reachable as `uv run just` gets one slot, not a crash before the run starts."""

# --- 6. bootstrap ---

# today: leased until this process (the MCP server) exits

"""When moving the slot to the base fails (a base that does not resolve), the lock taken for it is released."""

# --- 5. a failed reset leaks the slot lock ---

# before: the second start took the fence, and this run died of FencedError after its node ran

"""A second `yose run` of a live run id is refused before it takes the fence, so the live run keeps its journal and ends done."""

# --- 4. starting a live run id again kills the live run ---

"""SIGTERM (a supervisor's stop) ends the run and what its node started: nothing is left writing in the slot."""

# the run's own resume takes the slot back and stops what it left

# before: free, and a second writer started beside the orphan

# A writer that did outlive its runner (no sandbox does this for every child) still holds the slot.

# a sandboxed step dies with its runner

# the parent only, as an OOM kill does

"""When only the yose process is killed, its node's child lives on in the slot: the slot does not read free while it does,
    and the resume of that run stops the child before it runs anything."""

# a step writes only inside its slot

# --- 3. an orphaned child keeps writing in a slot that reads free ---

# today: finish runs with change read back from the journal and run-a's file gone

# leases slot-1 (clean), resets it, does its own work

"""A resumed run whose slot was leased and reset by another run must refuse, not replay 'change done' on the other run's tree."""

# --- 2. a resume takes a slot that is no longer its own ---

"""A fresh lease starts detached at the base (or on its own branch), never on the branch an earlier run made."""

# today: reset --hard moved the branch back to main

# died after commit, before push: the tree is clean, so the slot reads free

"""A run that committed on yose/<run> and died before push keeps its commit when another run leases the slot."""

# --- 1. slot reuse destroys committed, unpushed work ---

"""A repo with a real ``origin`` whose default branch is ``main``, as ``yose run`` expects."""

"""What a workflow's change and commit nodes do: a new file committed on ``yose/<run>``; the tree is clean afterwards."""

"""Assessment of crash recovery, slots and leases: each test states what SHOULD hold and fails on the code as merged."""

## test_box.py

"""Default factory launches put the entire CLI behind the process boundary."""

## test_boxed_steps.py

# hidden with the rest of HOME, as a real checkout is

# verify checks for mutation; the probe exercises the sandbox without committing in a gate.

# Identity is read by the factory outside the box.

"""Repository execution has one real process boundary, including scratch checkouts."""

## test_case.py

# each trial has its own run id

# records what it was given, then leaves output behind

# main moves on

# the lease was released

# the real solution lands after the case

# a run leaves output behind

# the repo moves on between trials

# main moves on; the case does not

"""A case restores to the same commit and environment every time, and a slot that differs is refused, not quietly used."""

## test_executors.py

"""The shell executor fills ``{task}``, ``{slot}`` and ``{run}`` once, in one pass."""

## test_git_environment.py

"""Hook location variables cannot redirect tests or trial cleanup into another repository."""

## test_integ_agent.py

"""The trusted project sandbox takes precedence over a danger-full-access license."""

## test_integ_place.py

# today: 2 again, run id case-<id>-t002 for a second, different trial

"""``next_number`` counts the record files, so one gap (a trial started with an explicit ``--trial``, a record removed)
    makes it hand out a number that exists: the new trial overwrites that record and takes that trial's run id, so the
    journal answers with the other trial's nodes and nothing runs."""

# today: [False], finish ran on a tree without the work its journal says was done

# refused: correct

"""Resuming the dead trial must give it its own work or refuse (as ``Pool.reacquire`` does with SlotReusedError).
    ``CasePool.reacquire`` checks nothing: the journal says ``change`` is done, so ``finish`` runs in a checkout that holds
    trial 2's state and none of trial 1's, and the trial is reported done."""

# today: pruned; three more checkouts were free and unused

"""The shared pool no longer resets a slot over a dead run's commits; the case pool still does: the next trial takes
    the same checkout, hard-resets it, deletes every ref and prunes, so the dead trial's commit is gone from the disk."""

"""Trial 1 commits in its checkout and its runner dies; trial 2 of the same case then runs to its end."""

# --- 6. the case pool: a new trial destroys a dead trial's work, and the dead trial then resumes in the new trial's checkout ---

# whatever proc.run started and did not reap: stop it, wait for it, close its pipe

# the group this test's own proc.run call started

"""Slim container images ship no ``ps`` (procps). ``proc.run`` documents that a command that cannot be started is exit 127,
    never an exception; noting the writer must not be the thing that raises. Today ``writers.note`` raises FileNotFoundError
    after the child was started, outside the ``try`` that would stop it: the run crashes and the child goes on in the slot."""

# --- 5. writers: without `ps` every node raises out of the run and leaves its child running ---

# today: killed by Pool.reacquire -> writers.stop

# noted before the restart

# the group lives on, its leader has ended

"""The runner dies with the machine (or its container), so the ``.writers`` row of its node stays. After the restart the
    same number is the id of a process group that has nothing to do with the factory and whose first process has ended (any
    ``launcher & exit``). ``alive`` reads "the leader is gone but members remain" as the noted group, so resuming the run
    sends that group SIGKILL, and until then ``status`` shows the slot as leased. A row must only match the group it noted.

    The group here is started by this test: a shell that leaves ``sleep`` behind in its own new session and ends."""

# --- 4. writers: a row left from before a restart gets an unrelated process group killed ---

# today: git_porcelain's error, for every run, until a person removes the lock

"""A node killed at its time limit (SIGKILL to its group, by design) while git wrote the index leaves ``index.lock``.
    The slot still reads free and clean, so every later ``acquire`` tries it first and raises git's error; slot-2 is free
    and is never tried. The pool should skip (or repair) the slot it cannot move and lease the next one."""

# --- 3. one slot git cannot check out stops every lease, also while other slots are free ---

# today: one entry "vendor" of mode 160000

"""``park`` promises that nothing is thrown away and all of it is in the commit. A nested repository's files are not:
    the parked commit holds only a link to a commit that exists nowhere but in the slot's folder."""

# today: "?? vendor/" in the slot run-2 was just given

"""A run that left a folder with its own ``.git`` (a clone, a test fixture, ``git init`` by an agent) is parked, and the
    next run then gets a clean slot. Today ``git add -A`` records the folder as a gitlink, the slot reads clean, and the
    detach at the next lease leaves the folder behind: the next run starts in a dirty slot (the shipped ``seal`` step dies on
    that), fails, is parked the same way, and so does every run after it, because the first free slot is always this one."""

# --- 2. park: a nested repository is parked as a bare link, and its folder is handed to the next run as leftovers ---

# today: SlotReusedError, run-a is lost with whatever its first node committed

# a second slot is idle the whole time

"""A run in state ``waiting`` (no license had quota) is told to come back at ``wake_at``: another run started meanwhile
    must take another slot, so the waiting run can go on. Today its clean slot reads free, the next run takes it (the first
    free one, even with a second slot idle), and the waiting run raises SlotReusedError for ever after."""

# --- 1. a run that waits for quota loses its slot to the next run, and can then never be resumed ---

"""Kill ``pid``, and its group when it leads one of its own: never the group the tests themselves run in."""

"""Every Popen object alive in this process (a test compares before and after to find the ones its own call made)."""

"""Whether ``pid`` is a process that still runs (a zombie nobody reaped does not count)."""

"""Adversarial review of slots, writers, park and the case pool on the combined branch: each test states what SHOULD hold.

Every test here fails on the code as merged. No test signals a process group it did not start itself.
"""

## test_loop.py

# factory startup never imports code from the project checkout

## test_outcome.py

"""Agent measurements survive terminal handling and journal replay."""

## test_prior.py

# nothing was pushed

# nothing was pushed

# this run's own log could not be read

# another step failed there

# the base step's log could not be read

# the base gate was green

# the base gate did not run

# the test step has a failure of the run's own

# never green: nothing is published on it

# The fake agent's moves: fix calc.py, add its test, write the pull request text the scope check asks for.

"""A red gate before a second attempt: was the repository failing already? Told from the base commit's own gate."""

## test_publish.py

# create was never called

# Another branch is never published, even if it points beyond the verified commit.

"""Publishing trusts receipts and main-repository data, never slot executable configuration."""

## test_retry_scope.py

"""Retry traversal against a real journal, without leasing or mutating a Git repository."""

## test_verify.py

# the tree moves under the gate

"""check-extra runs after the summarized steps: ok summary, then a non-zero exit, must be rejected."""

"""The producer-to-reader check: whatever spelling gate-runner writes for a failed step, the report must name it."""

# the new FAIL, not the old ok

# an old run's result

# only the tail

"""Verification reads the summary the gate leaves; it never trusts an old one or an exit code alone."""


Step 4 preserved reasons:

test_fakes.py:1: """Fake gates produce the same start timestamp as gate-runner."""

test_fakes.py:24: # Advance the fake clock during pytest: summary.started must precede the test, not follow it.


Step 4 preserved reasons:

test_integ_e2e.py:1: """The whole path through the real command line: ``python -m yosefactory run`` on a throwaway repo with an on-disk ``origin``.

Nothing here reaches a model or a network: ``claude``, ``codex``, ``gh``, ``just`` and ``uv`` are fakes first on PATH.
The fake ``uv run just check`` stands in for blueprint's gate-runner (it runs pytest and writes ``summary.json`` under the
git dir); the fake ``claude`` reads the prompt on stdin, makes a small real edit by prompt kind and prints stream-json.
Knobs are files in ``<world>/ctl`` because every child gets an allow-listed environment.

The tests guard what an operator or a supervising agent of an unattended run meets, including both workflows ending in a draft PR.
"""

test_integ_e2e.py:155: """Start a run and go on; with ``keep`` what it prints is kept for ``communicate``, so a failure shows both sides."""

test_integ_e2e.py:162: """Reap every runner this world started, then stop what is still running in (or was started from) this world's folder."""

test_integ_e2e.py:182: """The agent rows of the ledger; gate and run rows are left out."""

test_integ_e2e.py:197: """The processes whose folder is inside ``root`` or whose command line names it: only this test's world can have started them."""

test_integ_e2e.py:226: """What a supervisor needs from a refusal: no traceback, no 'internal error', and the reason where it reads results."""

test_integ_e2e.py:310: """The pool's setup lock, held by the test: every start of a run in this world stops just before it touches git."""

test_integ_e2e.py:315: """Forced, not timed: the first start holds the run and waits to set up; the second arrives while it waits."""

test_integ_e2e.py:332: """Both starts wait at the setup lock and are let go together: neither meets the other's git lock, each gets a slot."""

test_integ_e2e.py:350: """A supervisor (cron, a shell ``&&``, an agent reading the exit status) takes exit 0 as success: no PR was opened."""

test_integ_e2e.py:358: """The result names the node and nothing else: the reason is only in the journal (the event file has no output of an agent node)."""

test_integ_e2e.py:369: """One transient crash of the CLI (a dropped connection, a 529) ends the whole run: agent nodes have no retry of their own."""

test_integ_e2e.py:411: """Factory Python publishes with the GH_TOKEN that authenticates gh on a headless host."""

test_integ_e2e.py:417: """Every shell node writes a ``tool`` event with its output; the gate, the one a watcher most needs, writes none."""

test_integ_e2e.py:424: """A supervising agent sees ``internal error; trace_id=...`` for every refusal; the reason is on the server's stderr only."""

test_integ_e2e.py:439: """``workflows/README.md`` and both skills say ``yose run ...``; the package installs no ``yose`` command."""

test_integ_e2e.py:231: # What works today: kept green so a later change that breaks the whole path is seen.

test_integ_e2e.py:242: # the event file and the ledger agree

test_integ_e2e.py:266: # two red gates in the slot, and the one run on the untouched base after the first of them

test_integ_e2e.py:282: # install and seal come from the journal

test_integ_e2e.py:301: # one ran to the end, the other was told the run is going

test_integ_e2e.py:320: # the first has the run's lock and waits for the setup lock the test holds

test_integ_e2e.py:346: # Open findings.


Step 4 preserved reasons:

test_place.py:121: # the gate command is `uv run just check`: this one writes down the environment it was given
