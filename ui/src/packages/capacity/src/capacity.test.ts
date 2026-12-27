// @vitest-environment jsdom
import type { CapacityLane } from "@yose/contract";
import { expect, test, vi } from "vitest";
import { capacity, inUnit } from "./index";

const NOW = 1_000_000;
const lanes: CapacityLane[] = [
  {
    id: "claude",
    name: "claude",
    plan: "Max",
    model: "sonnet",
    state: "ok",
    windowPct: 62,
    forecastPct: 78,
    resetsAt: NOW + 5400,
    weekPct: 41,
    forecast: "lasts the window at this burn",
    slots: ["slot-1"],
    running: ["T-101"],
    waiting: [],
    statusAt: NOW - 100,
  },
  {
    id: "codex",
    name: "codex",
    plan: "Pro",
    state: "locked",
    windowPct: 100,
    lockedUntil: NOW + 3 * 86400,
    weekPct: 100,
    slots: ["slot-3"],
    running: [],
    waiting: ["T-104"],
    statusAt: NOW - 100,
  },
  { id: "old", name: "old", state: "ok", windowPct: 10, slots: [], running: [], waiting: [], statusAt: NOW - 2 * 3600 },
];

test("units", () => {
  expect(inUnit(3 * 86400)).toBe("3d");
  expect(inUnit(5 * 3600)).toBe("5h");
  expect(inUnit(10)).toBe("1m");
});

test("worst lane first; ring shows what is left, or the time to unlock when locked", () => {
  const el = document.createElement("div");
  capacity(el, lanes, { now: () => NOW });
  const rows = [...el.querySelectorAll<HTMLElement>(".yc2-lane")];
  expect(rows.map((r) => r.querySelector("b")!.textContent)).toEqual(["codex", "claude", "old"]);
  expect(rows[0]!.querySelector(".yc2-num")!.textContent).toBe("3d");
  expect(rows[1]!.querySelector(".yc2-num")!.textContent).toBe("38"); // 100 - 62
  expect(rows[1]!.textContent).toContain("resets in 2h"); // 5400 s rounds to 2h? 1.5h -> 2
});

test("a forecast hatch runs from used to forecast; week shows used", () => {
  const el = document.createElement("div");
  capacity(el, lanes, { now: () => NOW });
  const claude = el.querySelectorAll<HTMLElement>(".yc2-lane")[1]!;
  const hatch = claude.querySelector<HTMLElement>(".yc2-bar b")!;
  expect(hatch.style.left).toBe("62%");
  expect(hatch.style.width).toBe("16%");
  expect(claude.textContent).toContain("week 41% used");
  expect(claude.textContent).toContain("lasts the window at this burn");
});

test("numbers older than an hour grey the lane and say how old; tickets on the lane are clickable", () => {
  const el = document.createElement("div");
  const onTicket = vi.fn();
  capacity(el, lanes, { now: () => NOW, onTicket });
  const old = el.querySelectorAll<HTMLElement>(".yc2-lane")[2]!;
  expect(old.dataset.stale).toBe("true");
  expect(old.textContent).toContain("numbers are 2h old");
  el.querySelector<HTMLElement>(".yc2-chip")!.click();
  expect(onTicket).toHaveBeenCalledWith("T-104");
});

test("ordered plans: sorted by order, role badges in words, summary, used-up is hatched not red", () => {
  const base = { state: "ok" as const, windowPct: 20, slots: [], running: [], waiting: [] };
  const ls: CapacityLane[] = [
    { ...base, id: "b", name: "codex", order: 2, role: "next", usageKnown: false, launches: 7, tokens: 12400 },
    { ...base, id: "a", name: "claude-max", order: 1, role: "exhausted", exhaustedUntil: NOW + 600, state: "locked", windowPct: 100 },
    { ...base, id: "c", name: "api", order: 3, role: "standby" },
  ];
  const el = document.createElement("div");
  capacity(el, ls, { now: () => NOW });
  const rows = [...el.querySelectorAll<HTMLElement>(".yc2-lane")];
  expect(rows.map((r) => r.querySelector(".yc2-order")!.textContent!.trim())).toEqual(["1", "2", "3"]);
  expect(rows[0]!.querySelector(".yc2-role")!.textContent).toMatch(/^✕ USED UP · back at \d\d:\d\d$/);
  expect(rows[0]!.querySelector(".yc2-hatched")).not.toBeNull();
  expect(rows[1]!.querySelector(".yc2-role")!.textContent).toBe("NEXT");
  expect(rows[1]!.textContent).toContain("usage not reported · 7 launches · 12.4k");
  expect(rows[1]!.querySelector(".yc2-bar")).toBeNull();
  expect(rows[2]!.querySelector(".yc2-role")!.textContent).toBe("STANDBY");
  expect(el.querySelector(".yc2-summary")!.textContent).toMatch(/^Now: codex \(claude-max used up, back at \d\d:\d\d\)\.$/);
  expect(el.querySelector(".yc2-note")!.textContent).toContain("Plans in the order they are tried.");
});
