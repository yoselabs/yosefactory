import { expect, test } from "vitest";
import { type EventLine, RunFollow } from "./follow";
import { contextShare, health, problems } from "./index";

const lines: EventLine[] = [
  { at: 100, type: "node", node: "implement", attempt: 1, state: "start" },
  { at: 100, type: "start", node: "implement", attempt: 1, model: "sonnet-5.5" },
  { at: 101, type: "tool", node: "implement", id: "t1", text: "just test", done: false },
  { at: 131, type: "tool", node: "implement", id: "t1", text: "just test", done: true, ok: false, exit: 1, ms: 30000, out: "a\nFAILED b\n" },
  { at: 132, type: "tokens", input: 1000, cached: 800, output: 50, cache_write: 100 },
  { at: 140, type: "end", node: "implement", status: "done", cost_usd: 0.05 },
];

test("a command running, then failing, shows up as events and as counts", () => {
  const f = new RunFollow(0);
  const a = f.push(lines[0]!);
  const b = f.push(lines[1]!);
  expect(a[0]!.text).toBe("implement (attempt 1)");
  expect(b).toEqual([]);
  expect(f.status.model).toBe("sonnet-5.5");
  f.push(lines[2]!);
  expect(f.status.running).toEqual({ text: "just test", startedAt: 101 });
  expect(f.status.commands.total).toBe(1);
  const end = f.push(lines[3]!);
  expect(end[0]).toMatchObject({ type: "tool", id: "t1", ok: false, ms: 30000, exit: 1 });
  expect(end.slice(1).map((e) => e.text)).toEqual(["a", "FAILED b"]);
  expect(f.status.running).toBeUndefined();
  expect(f.status.commands).toMatchObject({ total: 1, failed: 1 });
});

test("tokens split fresh, cached and written; cost adds up; what is not reported stays unknown, never 0", () => {
  const f = new RunFollow(0);
  for (const l of lines) f.push(l);
  expect(f.status.tokens).toEqual({ input: 100, output: 50, cacheRead: 800, cacheCreate: 100 });
  expect(f.status.costUsd).toBe(0.05);
  expect(f.status.compactions).toBeNull();
  expect(f.status.context).toEqual({ used: null, max: null });
  expect(contextShare(f.status.context)).toBeNull();
  f.push({ at: 141, type: "tokens", input: 10, context: 150000, window: 200000, compactions: 2 });
  expect(f.status.compactions).toBe(2);
  expect(f.status.context).toEqual({ used: 150000, max: 200000 });
});

test("a run that reports only a finished command (the shell node) counts it once", () => {
  const f = new RunFollow(0);
  f.push({ at: 5, type: "tool", node: "gate", attempt: 1, id: "gate-1", text: "just check", done: true, ok: true, exit: 0, ms: 900, out: "" });
  expect(f.status.commands.total).toBe(1);
});

test("silence turns a followed run quiet, then stuck, and a late line brings it back", () => {
  const f = new RunFollow(100);
  f.push({ at: 100, type: "tool", id: "t", text: "pytest", done: false });
  expect(health(f.status, 105, { quietAfter: 10, stuckAfter: 30 })).toBe("working");
  expect(health({ ...f.status, running: undefined }, 125, { quietAfter: 10, stuckAfter: 30 })).toBe("quiet");
  expect(health({ ...f.status, running: undefined }, 200, { quietAfter: 10, stuckAfter: 30 })).toBe("stuck");
  f.push({ at: 201, type: "assistant", text: "still here" });
  expect(health({ ...f.status, running: undefined }, 202, { quietAfter: 10, stuckAfter: 30 })).toBe("working");
  expect(problems(f.status, 202, "working")).toEqual([]);
});

test("the tokens of a request go to the call it issued; a turn with no call adds only to the totals", () => {
  const f = new RunFollow(0);
  f.push({ at: 1, type: "tool", id: "t", text: "ls", done: false });
  const a = f.push({ at: 1, type: "tokens", input: 1000, cached: 800, output: 40, cache_write: 100 });
  expect(a).toEqual([{ type: "tool", text: "ls", id: "t", ts: 1, tok: { in: 200, cached: 800, out: 40 } }]);
  expect(f.push({ at: 2, type: "tokens", input: 5, output: 5 })).toEqual([]);
});
