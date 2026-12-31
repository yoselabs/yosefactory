# What a step is told, and what it hands on

Measured on 16 past tasks from this repository and shelf (192 agent runs, 2026-12-27). Every effect is small and each cell is one
run, so treat these as directions, not savings. Full numbers: `experiments/context-recipe/report.md` in the project files.

## At the start of a step

| Give | Why |
|---|---|
| The ticket, with public names, signatures and messages written out exactly | Every variant passed 15 of 16 with such tickets; context decided cost, not correctness |
| The command that runs the tests | Same in every variant |
| Paths of the files the change will touch, when the ticket writer knows them | Cheaper on 12 of 16 tasks, about one tool call fewer |

| Leave out | Why |
|---|---|
| The whole AGENTS.md | Dearer on 13 of 16 tasks (about 10%), same pass rate, and 2 runs wrote spec documents nobody asked for |
| A repository map | Cheaper on only 5 of 16 |
| Pasted file contents | Saves a read, costs it back in the prompt |

Short working rules ("smallest change", "names in the task are exact") did not change the pass rate. With paths, fewer runs touched
unrelated files (1 of 16 against 4). The prompt files in `workflows/prompts/` already carry such rules.

## Between steps

A step ends its answer with a `## Handoff` note of at most 150 words (`yosefactory.brief`): goal, change per file, tests, pitfalls,
open. The next step gets that note, not the full output. An implementer did as well from the note as from the full output (14 of 16
either way), and the note was six times smaller.

An item under "open" is settled from the task, not skipped: the one failure a handoff caused was an investigator calling a
requirement of the ticket "undefined" and two implementers then dropping it.

For a task small enough to fit one ticket, an investigation step before the implementer doubled tokens and time and did not raise the
pass rate. Keep it for work that needs it.
