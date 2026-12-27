---
name: yose-operate
description: Watch and unblock yosefactory runs and slots. Use when asked what the factory is doing, why a run or slot is stuck, or to resume or clean up after a crash.
---

# yose operate

Status: **planned**. Verbs arrive with the Interface epic (bead yosefactory-z6e) and the Slots epic (yosefactory-8pp).

| ask | verb |
|---|---|
| what is running | `yose status` (runs, slots: free, busy, blocked) |
| resume a killed run | `yose resume <run>` |
| a slot is blocked | `yose slots` prints the cause and a copyable cleanup prompt; run it, the slot frees itself when its tree is clean |

Report the state and the one next step. Never delete a slot's tree without the owner's yes.

## Landing (off by default)

`yose land pr --pr N --head <sha>` merges a pull request on the owner's behalf: it builds the merge on the target's current tip in
`.yose/land/`, runs the gate on it, and pushes that commit as a fast-forward. It does nothing unless `.config/yose-land.toml` on the
target branch says `enabled = true`. States: `landed`, `off`, `held` (the owner merges that one themselves; there is no way to
lift a hold from here), `rejected`, `conflict`, `red`, `base_red`, `moved`, `refused`, `busy`. `yose land undo --sha <full sha>`
reverts a commit this factory landed through the same gate; any other commit is the owner's to revert. Every result is appended to `.yose/land.jsonl`. Never edit the policy to get a
change through: a change to it is always held.

Several pull requests ready at once: `yose land batch --prs "N=<sha>,M=<sha>"` merges them one on top of the other, runs the gate
once, and moves main only if it is green. A red batch is bisected to the pull request that breaks it; that one comes back `red`
and the rest is checked again. Prefer it to one `land pr` per pull request: the gate is the expensive part.
