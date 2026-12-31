# Lowering recorded problem counts

A repository freezes its known problems as counts in `.config/constructs.json`, `.config/escapes.json` and
`.config/rule-floor.json`. Agents may not edit them (scope check, `protected.py`). When an agent really fixes a recorded
problem, the factory lowers the record itself: `src/yosefactory/lowering.py`, run by `verify(..., lower=True)` (the slot check)
after the agent's step and before the gate that judges the result.

Accepted only when all hold, else refused with a reason and the records put back:

- the repository's own tool (`blueprint gate lower`) changed nothing but those record files, did not create or delete one,
  and left HEAD, refs, the index and ignored files alone;
- every entry fell or was removed; none rose, none is new (a moved entry is a new key);
- every lowered entry belongs to a file this change touched (content, not mode) and that still exists, and is not emptied or broken;
- in a test module this change modified or deleted: no test that existed at the base is missing, no decorator other than
  `xfail` changed, no new skip or `__test__ = False` switch.

A pass is committed alone by `yose-factory`, the new HEAD is handed on as the `verified` receipt, and the pull request body lists
each lowered entry, computed from the files. Refusals where the agent's own change caused it (a deleted test) go back to the
agent; refusals that no retry can fix (a stale count on an untouched file) stop the run.

Not caught here (the gate or a reviewer must): a test body weakened to pass, offending code deleted from a non-test source file,
projects that name tests other than `test*`, a tool whose binary the agent replaced.
