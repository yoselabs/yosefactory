// @vitest-environment jsdom

import type { RunCard } from "@yose/contract";
import { expect, test, vi } from "vitest";
import { board, type LaneDef } from "./index";

const lanes: LaneDef[] = [
  { id: "ready", title: "Ready", color: "#888" },
  { id: "run", title: "Running", color: "#00f" },
];
const cards: RunCard[] = [{ id: "T-1", title: "a", lane: "ready", cost: null }];

test("cost shows only near or over budget, never as $0 or $?", () => {
  const el = document.createElement("div");
  board(el, {
    lanes,
    cards: [...cards, { id: "T-2", title: "b", lane: "ready", cost: 1.7, budgetUsd: 2 }, { id: "T-3", title: "c", lane: "ready", cost: 0.2, budgetUsd: 2 }],
  });
  expect(el.textContent).toContain("$1.70 / $2.00");
  expect(el.textContent).not.toContain("$0");
  expect(el.textContent).not.toContain("$?");
});
test("arrow right moves the card and reports it", () => {
  const el = document.createElement("div");
  document.body.append(el);
  const onMove = vi.fn();
  board(el, { lanes, cards, onMove });
  el.querySelector<HTMLElement>(".yb-card")!.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight" }));
  expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: "T-1", lane: "run" }), "ready", "run");
  expect(el.querySelector('[data-lane="run"] .yb-card')).not.toBeNull();
});

test("swim lanes: cards land in their row; dropping on another row reassigns swim", () => {
  const el = document.createElement("div");
  const onMove = vi.fn();
  const cs: RunCard[] = [
    { id: "A", title: "a", lane: "ready", cost: 0, swim: "slot-2" },
    { id: "B", title: "b", lane: "ready", cost: 0 },
  ];
  board(el, {
    lanes,
    cards: cs,
    onMove,
    swimlanes: [
      { id: "slot-1", title: "slot-1" },
      { id: "slot-2", title: "slot-2" },
    ],
  });
  expect(el.querySelector('[data-swim="slot-2"][data-lane="ready"] [data-id="A"]')).not.toBeNull();
  expect(el.querySelector('[data-swim="slot-1"][data-lane="ready"] [data-id="B"]')).not.toBeNull(); // no swim: first row
  const drop = el.querySelector<HTMLElement>('[data-swim="slot-1"][data-lane="ready"]')!;
  const ev = new Event("drop", { bubbles: true, cancelable: true }) as Event & { dataTransfer?: unknown };
  ev.dataTransfer = { getData: () => "A" };
  drop.dispatchEvent(ev);
  expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: "A", swim: "slot-1" }), "ready", "ready");
});

test("a card shows health, a calm waiting line, and a dot only for attention newer than the last look", () => {
  const el = document.createElement("div");
  const seen: Record<string, number> = { a: 50, b: 100 };
  board(el, {
    lanes: [{ id: "run", title: "Running", color: "#7aa2f7" }],
    cards: [
      {
        id: "a",
        title: "A",
        lane: "run",
        cost: null,
        health: "stuck",
        elapsedSec: 125,
        failed: 2,
        attention: [
          { kind: "failure", at: 40 },
          { kind: "failure", at: 60 },
        ],
      },
      { id: "b", title: "B", lane: "run", cost: null, wait: { wakeAt: 1000 + 1380, plan: "claude-max" }, attention: [{ kind: "question", at: 90 }] },
    ],
    seenAt: (id) => seen[id] ?? 0,
    now: () => 1000,
  });
  const [a, b] = [...el.querySelectorAll<HTMLElement>(".yb-card")] as [HTMLElement, HTMLElement];
  expect(a.querySelector(".yb-health")!.textContent).toBe("2m · 2 failed");
  expect(a.querySelector<HTMLElement>(".yb-health")!.dataset.health).toBe("stuck");
  expect(a.querySelector<HTMLElement>(".yb-new")!.title).toBe("1 new failure since you last looked");
  expect(b.dataset.waiting).toBe("true");
  expect(b.querySelector(".yb-wait")!.textContent).toContain("Waiting until");
  expect(b.querySelector(".yb-new")).toBeNull(); // the question came before the last look
});
