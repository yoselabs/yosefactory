# Feature controller

One feature goes from the owner's words to "ready for review". Boundaries follow `/mnt/project-files/factory/contracts.md`.

## Parts (all in `yosefactory.feature`)

| Module | Job |
|---|---|
| `record` | The private records folder (`$YOSE_RECORDS`, default `~/.yose/records`): `source/NNN.txt` verbatim words, `spec.json`, `feature.json`, `plan.json`, `questions.json`. Atomic writes. |
| `spec`, `steps` | Spec shape and gate (quotes found in the stored words, one proof per point, a costly decision is never defaulted); propose, grill, `go`, split. A model is a function `(role, prompt) -> text`. |
| `plan` | Plan gate: unique keys, known points and needs, no cycle, every point served, size at most m, tasks with overlapping predicted files get an order (lock and registry files excluded). |
| `derive` | `Inputs -> View`: pure. Feature state is the contract's first-true-row table; task state is waiting, ready, running, parked, merged, deferred. Nothing is stored. |
| `controller` | `advance(world)` does the idempotent next actions; `settle` repeats it. |
| `ports` | Small interfaces: `Tracker`, `Builder`, `Integrator`, `Prover`, `Pager`. |
| `stand_ins` | File-backed tracker and builder, a real-git integrator and a command prover. They exist so the flow runs and is tested today; each is replaced by its library when that is tagged. |
| `verbs` | `yose feature new, say, spec, next, answer, go, show`: the tool proposes, the gate decides, his words are stored by the verb. |

## What `advance` does, in order

1. Not planned: split (once), file parent and children (refused if any text repeats eight words of his), then stamp `planned`.
2. Open the feature branch once.
3. Submit built runs to the integrator, close tasks it has merged.
4. Start ready tasks into free slots from the tip, unless paused or the tip is red.
5. Ask the owner (once each) about parked tasks and a red tip.
6. At `complete`: capture proofs for points without a fresh one, then build the page.

Every guard comes from data: a merged task is whatever the integrator's events say, a closed one whatever the tracker says. A kill between any two actions is repaired by the next pass.

## Grilling (three rounds, before the code)

1. **Structure.** Phase is never stored (a stored phase can disagree with the world after a kill). The tracker is the only plan; `plan.json` is a staging copy that exists only so a kill during filing does not re-ask the model for a different plan, and `planned` is stamped after the last child. The runner never edits the record, the controller never edits code.
2. **Failure.** A conflict or red check sends the task back to ready, to run from the new tip, with the failure by reference only. Three failures park it and ask once; only its dependents wait. A run in the integrator without a verdict counts as running, so it is neither started nor submitted twice. "Which head the verdict belongs to" needs the event to carry the submitted head (see Open).
3. **Privacy and size.** Spec points, task titles, briefs and acceptance are the only text that leaves the records folder, and they pass the eight-word test against every stored message. The first version does not do amendments, stale tasks, shipping or the review page itself.

## Open

- The integrator events must carry `head` (the submitted commit) for merged, conflict, red, held. Without it a stale verdict cannot be told from a fresh one. Asked of the contracts owner.
- `planned` in `feature.json` replaces "no children yet" as the planning test, because filing many children is not atomic.
- `ask` (the model function) is not yet bound to `agent.py`; verbs take a spec proposed by the tool. Grilling and split need that binding for a real run.
- Real adapters: runner-as-`Builder` (`yose run` per task from a slot), any-tracker with parent and needs, any-land, any-proof, the review page.
- Swapping routing and usage for any-route and any-usage is not done here: the schemas differ (strict rows with reservations and decimals, a model catalogue instead of per-licence models) and `agent.py` is being changed by other work. It needs its own change, with the local `routes.toml` and `usage.jsonl` converted.
