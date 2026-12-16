---
name: yose-run
description: Run a yosefactory workflow against a repository until a pull request is open. Use when asked to have the factory take a task, ticket or repo to a PR, or to start a run with yose.
---

# yose run

Status: **planned**. The `yose` verbs arrive with the Interface epic (bead yosefactory-z6e); until then this skill is the contract, not a working command.

1. Pick the task: a ready bead or a stated goal. Never invent one.
2. `yose run <workflow> --repo <name>`: one run, one slot, journaled.
3. The run ends in an opened draft PR or a typed reason. Report the PR link or the reason; nothing else.
4. A killed run is resumed with `yose resume <run>`, never restarted.

The gate is the repo's own `just check` through blueprint; read `.git/gate-logs/<run>/summary.json`, do not rerun tests by hand.
