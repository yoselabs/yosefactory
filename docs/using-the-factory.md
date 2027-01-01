# Using the factory

One command runs everything: `just run` (from the repository, on the machine that has the tools). It starts the always-on loop and the page at http://127.0.0.1:8765. Ctrl-C stops it; start it again and everything carries on from where it was. Nobody calls `advance` by hand: the loop looks at every feature that has a go on each tick and moves it forward, next to the ordinary tickets.

Your raw words are kept in a private folder, `$YOSE_RECORDS` (default `~/.yose/records`), outside any repository. Only cleaned text reaches the tracker and pull requests.

## Give it an idea

From Claude Code, Codex or herdr, in this repository, with your own words:

    yose feature new                                   # prints the feature id, F-<date>-<hex>
    yose feature say F-... "what you want, as you'd say it" --by owner
    yose feature draft F-...                           # the agent proposes the spec and grills it
    yose feature next F-...                            # what is open: questions, objections

Say more with `feature say` at any time. When the spec reads right, say go:

    yose feature go F-... --by owner --estimate-usd 6

Go is refused with the reasons while a question is open. After go, the loop splits the spec into subtasks (beads children with real dependencies), runs the ready ones in slots (as many as there are slots), merges the passing ones into the feature branch, runs the full check, and proves each point. It stops at **ready for review**.

## Where to answer questions

Open questions are listed by `yose feature next F-...` and on the feature's page. Answer with `yose feature answer F-... <question> "<value>" --by owner`, or in the page. The feature carries on by itself.

## Where to review

Open the page and pick the feature. You see the points and their proof, the tasks, the merges, the code by layer.

To talk a review through with an AI, let it run `yose feature brief F-...` (also offered over `yose mcp`): the promises with their proof, the subtasks and their files, cost, the AI review's notes, earlier send-backs, and every picture as a file path it can open. `--file <path>` returns one file's changes. It only reads; the acts below stay yours.

In the review you can:

- **Accept**: records your approval of exactly this tip. It merges **nothing**. The page then shows the commands to push the feature branch and open the pull request; you merge it yourself.
- **Send back**: each comment becomes a new task on the same feature. The feature builds it, runs the checks and proofs again, and comes back for review. Accept is cleared.
- **Waive** a point that cannot be proven yet, or mark a look-point as looked at; both are recorded with your words.
- **Comment** without sending back.

## What to do when stuck

- A task parks after three failed tries: the feature shows "parked" and a question asks you to retry, rewrite or defer it.
- A change the full check breaks is found by bisect, reverted from the feature branch, and its task is reopened and built again with the failure report.
- The cost cap (default 8 USD per feature, `yose.toml` `[feature]`) stops spending; raise it in the file and the loop continues.
- A repository box that is not available makes the loop refuse to run agent commands; it never runs them outside the box.
- `python -m yosefactory.loop status` shows what the loop holds; `stop` stops it.

## Where a feature starts from

When the owner says go and the feature opens, the factory records, in its own state folder (`.yose/feature/integrate/pins.json`), the base URL (the repository's `origin`, or `base_from` under `[feature]` in `yose.toml`) and fetches origin's `main` itself; the exact commit is recorded too. From then on only that record is used: agents in slots can change the shared Git config, so a changed origin URL, or a Git rewrite of the recorded URL, stops the feature with the reason and nothing merges. A repository with neither an origin nor `base_from` has no base and the feature stops and asks. After you merge a feature, the next one starts from the updated `main`.

## Limits and failures

Spending is limited three ways, defaults in code, each settable in `yose.toml` `[feature]`: `cap_usd` (8) for shaping and grilling, `run_budget_usd` (8) for each subtask run, `feature_cap_usd` (40) for everything one feature spends, repairs and send-backs included. At the feature limit nothing new starts, the feature shows as stuck with the amount spent, and it asks you. If the factory itself fails on a feature, the failure shows on that feature as a question and the loop carries on with the others, retrying with a growing delay.
