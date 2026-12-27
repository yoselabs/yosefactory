import { expect, test } from "vitest";
import { type CapacityLane, capacitySummary, fmtClock, laneOf, waitText, waitTone } from "./index";

const NOW = Math.floor(new Date(2026, 5, 1, 13, 47, 0).getTime() / 1000); // local 13:47
const at = (h: number, m: number, dayOff = 0) => Math.floor(new Date(2026, 5, 1 + dayOff, h, m, 0).getTime() / 1000);

test("waitText: the four strings", () => {
  expect(waitText({ wakeAt: at(14, 10), plan: "claude-max" }, NOW)).toBe("Waiting until 14:10 · claude-max resets (in 23m)");
  expect(waitText({ wakeAt: at(18, 30), plan: "claude-max" }, NOW)).toBe("Waiting until 18:30 · claude-max resets");
  expect(waitText({ wakeAt: null, plan: "codex", retryAt: NOW + 1800 }, NOW)).toBe("Waiting · retry at 14:17 · codex gave no reset time");
  expect(waitText({ wakeAt: null, plan: "codex" }, NOW)).toBe("Waiting · retry at 14:17 · codex gave no reset time");
  expect(waitText({ wakeAt: NOW - 12 * 60, plan: "claude-max" }, NOW)).toBe("Wake time passed 12m ago · rerun to continue");
});

test("waitText prefixes the weekday for another day; fmtClock", () => {
  const w = at(9, 0, 1);
  expect(waitText({ wakeAt: w, plan: "p" }, NOW)).toMatch(/^Waiting until [A-Z][a-z]{2} 09:00 · p resets$/);
  expect(fmtClock(at(9, 5))).toBe("09:05");
});

test("waitTone is amber only when the wake time passed", () => {
  expect(waitTone({ wakeAt: NOW + 60, plan: "p" }, NOW)).toBe("calm");
  expect(waitTone({ wakeAt: null, plan: "p" }, NOW)).toBe("calm");
  expect(waitTone({ wakeAt: NOW - 1, plan: "p" }, NOW)).toBe("amber");
});

const L = (name: string, order: number, role: CapacityLane["role"], extra: Partial<CapacityLane> = {}): CapacityLane => ({
  id: name,
  name,
  state: "ok",
  windowPct: 10,
  slots: [],
  running: [],
  waiting: [],
  order,
  role,
  ...extra,
});

test("capacitySummary, four variants", () => {
  expect(capacitySummary([L("A", 1, "in-use"), L("B", 2, "next")], NOW)).toBe("Now: A. Next: B when it runs out.");
  expect(capacitySummary([L("A", 1, "exhausted", { exhaustedUntil: at(14, 10) }), L("B", 2, "in-use")], NOW)).toBe("Now: B (A used up, back at 14:10).");
  expect(
    capacitySummary([L("A", 1, "exhausted"), L("B", 2, "exhausted")], NOW, [
      { wakeAt: at(15, 0), plan: "b" },
      { wakeAt: at(14, 10), plan: "claude-max" },
    ]),
  ).toBe("All plans used up. 2 runs waiting; first wake 14:10 (claude-max).");
  expect(capacitySummary([L("A", 1, "in-use")], NOW)).toBe("Now: A. No other plan.");
});

test("a waiting run is in the run lane", () => {
  expect(laneOf("waiting")).toBe("run");
});
