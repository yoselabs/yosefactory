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
