import { expect, test } from "vitest";
import { seenStore, summary, unseen } from "./summary";

const base = { now: 1000, health: "working" as const };

test("attempt, last failure and now, joined; empty clauses are dropped", () => {
  expect(summary({ ...base, attempt: 2, maxAttempts: 3, failedNode: "gate", running: { text: "just test", kind: "test", startedAt: 990 } })).toBe(
    "Attempt 2 of 3 · gate failed · re-running tests",
  );
  expect(summary({ ...base, running: { text: "apply_patch src/core/retry.py", kind: "edit", startedAt: 990 } })).toBe("Editing retry.py");
  expect(summary({ ...base, running: { text: "just test", kind: "test", startedAt: 990 } })).toBe("Running tests");
  expect(summary({ ...base, failedCommands: 3 })).toBe("3 commands failed · thinking");
});

test("hold, stuck, done and stopped beat the running command", () => {
  expect(summary({ ...base, health: "blocked", hold: "keep the old flag?" })).toBe("Needs you: keep the old flag?");
  expect(summary({ ...base, health: "stuck", silentFor: 400 })).toBe("Silent for 6m");
  expect(summary({ ...base, health: "done", done: { sec: 840, costUsd: 0.42 } })).toBe("Landed in 14m · $0.42");
  expect(summary({ ...base, health: "stuck", stopped: { stage: "gate", reason: "two identical failures" } })).toBe("Stopped at gate: two identical failures");
});

test("a run waiting for quota says so, calmly", () => {
  expect(summary({ ...base, wait: { wakeAt: 1000 + 600, plan: "claude-max" } })).toContain("Waiting until");
});

test("seen store keeps the last look per ticket; unseen counts newer attention only", () => {
  const mem: Record<string, string> = {};
  const store = seenStore({
    getItem: (k) => mem[k] ?? null,
    setItem: (k, v) => {
      mem[k] = v;
    },
  });
  expect(store.get("T-1")).toBe(0);
  store.mark("T-1", 50);
  expect(store.get("T-1")).toBe(50);
  expect(
    unseen(
      [
        { kind: "failure", at: 40 },
        { kind: "failure", at: 60 },
        { kind: "question", at: 70 },
      ],
      store.get("T-1"),
    ),
  ).toEqual({ failures: 1, questions: 1 });
  expect(unseen(undefined, 0)).toEqual({ failures: 0, questions: 0 });
});

test("the now clause can be left out when a status sentence already says it", () => {
  expect(summary({ ...base, attempt: 2, maxAttempts: 3, failedNode: "gate", withNow: false })).toBe("Attempt 2 of 3 · gate failed");
  expect(summary({ ...base, withNow: false })).toBe("");
});
