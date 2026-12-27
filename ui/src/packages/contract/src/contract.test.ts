import { expect, test } from "vitest";
import {
  cacheRatio,
  contextShare,
  failureRate,
  health,
  laneOf,
  needsYou,
  problems,
  project,
  type RunStatus,
  SLOT_NODE,
  ticketProgress,
  totalSpent,
} from "./index";

test("totalSpent keeps unknown usage apart from zero", () => {
  expect(
    totalSpent([
      { run: "a", spent: 1.5 },
      { run: "b", spent: null },
      { run: "c", spent: 0 },
    ]),
  ).toEqual({ known: 1.5, unknown: 1 });
});

const fp = (stage: string) => ({ stage, version: "v", input: "x" });
test("project orders by time, counts attempts, marks failure", () => {
  const ev = project([
    { run: "r", fingerprint: fp("gate"), value: JSON.stringify({ ok: false, output: "FAIL a\nFAIL b" }), at: 3 },
    { run: "r", fingerprint: fp("gate"), value: JSON.stringify({ ok: true, output: "ok" }), at: 4 },
    { run: "r", fingerprint: fp(SLOT_NODE), value: "slot-1", at: 1 },
  ]);
  expect(ev[0]).toMatchObject({ type: "system", text: "leased slot-1" });
  expect(ev.filter((e) => e.type === "error")).toHaveLength(2);
  expect(ev.filter((e) => e.type === "tool").map((e) => e.text)).toEqual(["gate (attempt 1)", "gate (attempt 2)"]);
});
test("odd value becomes a system line", () => {
  expect(project([{ run: "r", fingerprint: fp("n"), value: "not json", at: 1 }])[0]!.type).toBe("system");
});
test("lane", () => {
  expect(laneOf("stuck")).toBe("hold");
  expect(laneOf("done")).toBe("done");
});

const base: RunStatus = {
  harness: "claude-code",
  model: "m",
  startedAt: 0,
  lastEventAt: 100,
  turns: { last: null, median: null },
  tokens: { input: 100, output: 50, cacheRead: 700, cacheCreate: 200 },
  commands: { total: 20, failed: 3 },
  costUsd: null,
  compactions: 1,
  context: { used: 50_000, max: 200_000 },
};
test("problems: plain sentences, worst first, only what deserves a look", () => {
  const calm = { ...base, commands: { total: 20, failed: 1 }, context: { used: 10, max: 100 } };
  expect(problems(calm, 110, "working")).toEqual([]);
  const bad = {
    ...base,
    commands: { total: 10, failed: 4, failures: [{ text: "pytest", at: 1, exit: 1 }] },
    quota: [{ label: "work", remaining: 5, total: 100 }],
    context: { used: 80, max: 100 },
  };
  const ps = problems(bad, 400, "stuck");
  expect(ps.map((p) => p.id)).toEqual(["failed-commands", "stuck", "quota-work"]);
  expect(ps[0]!.items).toEqual(["pytest (exit 1)"]);
});
test("ticket progress", () => {
  expect(
    ticketProgress({
      id: "T",
      title: "t",
      status: "open",
      description: "",
      acceptance: [
        { text: "a", done: true },
        { text: "b", done: false },
      ],
    }),
  ).toEqual({ done: 1, total: 2 });
});
test("derived ratios", () => {
  expect(cacheRatio(base.tokens)).toBeCloseTo(0.7);
  expect(cacheRatio({ ...base.tokens, cacheRead: null })).toBeNull();
  expect(failureRate(base.commands)).toBeCloseTo(0.15);
  expect(failureRate({ total: 0, failed: 0 })).toBeNull();
  expect(contextShare(base.context)).toBe(0.25);
  expect(contextShare({ used: 1, max: null })).toBeNull();
});
test("health judges silence against what is in flight", () => {
  expect(health(base, 110)).toBe("working");
  expect(health(base, 140)).toBe("quiet");
  expect(health(base, 230)).toBe("stuck");
  const running = { ...base, running: { text: "pytest", startedAt: 90 } };
  expect(health(running, 230)).toBe("quiet"); // 130 s of silence, but a command is running
  expect(health(running, 470)).toBe("stuck");
  expect(health(base, 9999, { done: true })).toBe("done");
  expect(health(base, 9999, { blocked: true })).toBe("blocked");
});

test("real-session thresholds: a low steady failure rate is not a problem, a streak is; slow commands earn patience", () => {
  const long = { ...base, commands: { total: 8556, failed: 187 }, compactions: 31 };
  expect(problems(long, 110, "working")).toEqual([]); // 2.2% failures and 31 compactions over 200 h are normal
  const streak = { ...base, commands: { total: 40, failed: 4, recentFailed: 3 } };
  expect(problems(streak, 110, "working").map((p) => p.id)).toEqual(["failed-commands"]);
  const slow = { ...base, running: { text: "just test", startedAt: 90, p95: 300 } };
  expect(health(slow, 100 + 250)).toBe("working"); // under this command's own p95
  expect(health(slow, 100 + 500)).toBe("quiet");
  expect(health(slow, 100 + 700)).toBe("stuck"); // beyond twice its p95
});

test("the same command failing twice is flagged and grouped into one line", () => {
  const rep = {
    ...base,
    commands: {
      total: 30,
      failed: 2,
      failures: [
        { text: "just check", at: 1, exit: 2, note: "arch skipped" },
        { text: "just check", at: 2, exit: 2, note: "arch skipped" },
      ],
    },
  };
  const ps = problems(rep, 110, "working");
  expect(ps[0]!.items).toEqual(["just check ×2 (exit 2) · arch skipped"]);
  expect(problems({ ...base, context: { used: 95, max: 100 } }, 110, "working").map((p) => p.id)).toEqual(["context"]);
  expect(problems({ ...base, context: { used: 80, max: 100 } }, 110, "working")).toEqual([]);
});

test("needsYou: one list, stuck first, then failed gates, then questions; answered drop out", () => {
  const qs = [
    { id: "q1", run: "T-4", prompt: "p", options: ["a"], since: 50 },
    { id: "q2", run: "T-5", prompt: "p", options: ["a"], answer: "a" },
  ];
  const runs = [
    { id: "T-1", title: "One", health: "stuck" as const, silentSince: 10 },
    { id: "T-2", title: "Two", health: "working" as const, silentSince: 90, failedGate: "arch", gateAt: 80 },
    { id: "T-3", title: "Three", health: "working" as const, silentSince: 95 },
  ];
  const out = needsYou(qs, runs, 100);
  expect(out.map((n) => n.id)).toEqual(["stuck-T-1", "gate-T-2", "q1"]);
  expect(out[0]!.prompt).toBe("One may be stuck: no activity for 90 s.");
});
