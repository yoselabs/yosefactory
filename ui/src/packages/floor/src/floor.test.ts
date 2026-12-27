// @vitest-environment jsdom
import type { FloorSlot } from "@yose/contract";
import { expect, test, vi } from "vitest";
import { floor } from "./index";

const slots: FloorSlot[] = [
  { id: "s1", name: "slot-1", lane: "claude", state: "running", ticket: { id: "T-101", title: "Add retry cap" }, doing: "gate · attempt 2", since: 100 },
  { id: "s2", name: "slot-2", lane: "claude", state: "stuck", ticket: { id: "T-105", title: "Lease check" }, doing: "pytest", since: 0, problems: 1 },
  { id: "s3", name: "slot-3", lane: "codex", state: "free", idleWhy: "no ready work" },
  { id: "s4", name: "slot-4", lane: "codex", state: "held", ticket: { id: "T-104", title: "Which profile?" }, idleWhy: "waits on your answer" },
  { id: "s5", name: "slot-5", lane: "codex", state: "starting", ticket: { id: "T-106", title: "New thing" }, startup: "claimed · setup", since: 190 },
];

test("counts line first, then one row per slot saying what it does and for how long", () => {
  const el = document.createElement("div");
  floor(el, { slots, now: () => 220 });
  expect(el.querySelector(".yf-counts")!.textContent).toBe("2 running1 stuck2 free");
  const rows = [...el.querySelectorAll(".yf-slot")].map((r) => r.textContent);
  expect(rows[0]).toContain("gate · attempt 2 · 2m"); // 120 s
  expect(rows[1]).toContain("stuck 3m"); // 220 s since 0
  expect(rows[1]).toContain("⚠ 1");
  expect(rows[2]).toContain("no ready work");
  expect(rows[3]).toContain("waiting on you");
  expect(rows[3]).toContain("waits on your answer");
  expect(rows[4]).toContain("starting 30s · claimed · setup");
});

test("a row with a ticket opens it by click or Enter; a free slot does not", () => {
  const el = document.createElement("div");
  const onSelect = vi.fn();
  floor(el, { slots, onSelect, now: () => 220 });
  const rows = el.querySelectorAll<HTMLElement>(".yf-slot");
  rows[0]!.click();
  rows[1]!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
  rows[2]!.click();
  expect(onSelect.mock.calls).toEqual([["T-101"], ["T-105"]]);
});

test("waiting tickets show as a strip that is not bound to any slot", () => {
  const el = document.createElement("div");
  const onSelect = vi.fn();
  const f = floor(el, { slots: [], queue: [{ id: "T-103", title: "Journal ordinal" }], onSelect });
  expect(el.querySelector(".yf-queue")!.textContent).toContain("Up next (1)");
  el.querySelector<HTMLElement>(".yf-q")!.click();
  expect(onSelect).toHaveBeenCalledWith("T-103");
  f.update([]);
  expect(el.querySelector(".yf-queue")).not.toBeNull(); // update without a queue keeps the old one
});

test("a waiting slot is calm: dashed row, wait text, counted apart, not free or stuck", () => {
  const NOW = Math.floor(new Date(2026, 5, 1, 13, 47, 0).getTime() / 1000);
  const w: FloorSlot[] = [
    { id: "a", name: "slot-1", lane: "claude", state: "running", ticket: { id: "T-1", title: "x" }, doing: "gate", since: NOW },
    { id: "b", name: "slot-2", lane: "claude", state: "waiting", ticket: { id: "T-2", title: "y" }, wait: { wakeAt: NOW + 23 * 60, plan: "claude-max" } },
    { id: "c", name: "slot-3", lane: "claude", state: "waiting", ticket: { id: "T-3", title: "z" }, wait: { wakeAt: NOW - 720, plan: "claude-max" } },
    { id: "d", name: "slot-4", lane: "codex", state: "free" },
  ];
  const el = document.createElement("div");
  floor(el, { slots: w, now: () => NOW });
  expect(el.querySelector(".yf-counts")!.textContent).toBe("1 running2 waiting1 free");
  const rows = [...el.querySelectorAll<HTMLElement>(".yf-slot")];
  expect(rows[1]!.textContent).toContain("waiting");
  expect(rows[1]!.textContent).toContain("Waiting until 14:10 · claude-max resets (in 23m)");
  expect(rows[1]!.dataset.tone).toBe("calm");
  expect(rows[2]!.textContent).toContain("Wake time passed 12m ago · rerun to continue");
  expect(rows[2]!.dataset.tone).toBe("amber");
});
