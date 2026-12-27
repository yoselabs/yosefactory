// @vitest-environment jsdom
import type { HoldQuestion } from "@yose/contract";
import { expect, test, vi } from "vitest";
import { briefing } from "./briefing";
import { type Day, sampleDay } from "./fixture";

const NOW = 1_800_000_000;
const needs: HoldQuestion[] = [
  { id: "q1", run: "shf-641", prompt: "Which adapter?", options: ["beads", "any"], kind: "question", since: NOW - 42 * 60 },
  { id: "s1", run: "ogy-207", prompt: "may be stuck", options: ["Open"], kind: "stuck", since: NOW - 600 },
];
function mount(day: Day = sampleDay(NOW), n = needs) {
  const root = document.createElement("div");
  document.body.append(root);
  const o = { onOpen: vi.fn(), onWarning: vi.fn(), onAnswer: vi.fn(), onUndo: vi.fn(), onFloor: vi.fn(), onTrials: vi.fn(), sinceLabel: "23:40" };
  const b = briefing(root, o);
  b.update(day, n);
  return { root, o, b };
}
const q = (r: HTMLElement, s: string) => r.querySelector<HTMLElement>(s)!;

test("sentence, red dot (old need and bad warning), and sections shown", () => {
  const { root } = mount();
  expect(q(root, ".yb-sentence").textContent).toContain("4 running · 1 need you · 4 look off · 1 💤");
  expect(q(root, ".yb-dot").dataset.tone).toBe("red");
  expect(q(root, ".yb-needs").hidden).toBe(false);
  expect(q(root, ".yb-off").hidden).toBe(false);
  expect(q(root, ".yb-sentence").textContent).not.toContain("all quiet");
});

test("stuck needs are not listed", () => {
  const { root } = mount();
  expect(root.querySelectorAll(".yh-item").length).toBe(1);
  expect(root.textContent).not.toContain("may be stuck");
});

test("answering goes out as an intent", () => {
  const { root, o } = mount();
  root.querySelector<HTMLButtonElement>(".yh-row button")!.click();
  expect(o.onAnswer).toHaveBeenCalledWith(needs[0], "beads");
});

test("strip caps at 3, expands to the rest, one row per run", () => {
  const { root } = mount();
  const rows = () => root.querySelectorAll(".yb-off-row").length;
  expect(rows()).toBe(3);
  q(root, ".yb-off .yb-quiet").click();
  expect(rows()).toBe(4);
  expect(q(root, ".yb-off h2").textContent).toBe("Looks off · 4");
});

test("strip buttons fire the right intents", () => {
  const { root, o } = mount();
  const first = q(root, ".yb-off-row");
  expect(first.dataset.warning).toBe("w-stuck");
  expect(q(first, ".yb-expected").textContent).toBe("Wait");
  q(first, ".yb-eye").click();
  expect(o.onOpen).toHaveBeenCalledWith("ogy-207", { warning: "w-stuck", stage: undefined });
  q(first, ".yb-expected").click();
  expect(o.onWarning).toHaveBeenCalledWith(expect.objectContaining({ id: "w-stuck" }), "expected");
  q(first, ".yb-confirm").click();
  expect(o.onWarning).toHaveBeenCalledWith(expect.objectContaining({ id: "w-stuck" }), "real", "stop");
  const second = root.querySelectorAll<HTMLElement>(".yb-off-row")[1]!;
  expect(second.querySelector(".yb-expected")!.textContent).toBe("✓ Expected");
});

test("moving: sorted by burn ratio, nulls last, queue chips, landed, sent back and trials", () => {
  const { root, o } = mount();
  const ids = [...root.querySelectorAll(".yr")].map((e) => (e as HTMLElement).dataset.run);
  expect(ids.slice(0, 2)).toEqual(["tdp-58", "ogy-207"]);
  expect(q(root, ".yb-queue").textContent).toContain("⏳ OGY-215 (waits 🟢 Pro quota) · SHF-650 · SHF-651 🛫");
  expect(q(root, ".yb-landed-sec").textContent).toContain("✅ 4 landed since 23:40: OGY-201");
  expect(q(root, ".yb-landed-sec").textContent).toContain("↩ 1 sent back (conflict, retrying)");
  q(root, ".yb-undo").click();
  expect(o.onUndo).toHaveBeenCalledWith(633);
  q(root, ".yb-link").click();
  expect(o.onTrials).toHaveBeenCalled();
  (root.querySelector(".yr") as HTMLElement).click();
  expect(o.onOpen).toHaveBeenCalledWith("tdp-58");
  expect(q(root, ".yb-plans").textContent).toContain("🟠 Max 5h 62%");
});

test("moving caps at 8 with a link to the Floor", () => {
  const d = sampleDay(NOW);
  d.runs = Array.from({ length: 11 }, (_, i) => ({ ...d.runs[0]!, id: `r${i}` }));
  const { root, o } = mount(d);
  expect(root.querySelectorAll(".yr").length).toBe(8);
  q(root, ".yb-floor").click();
  expect(q(root, ".yb-floor").textContent).toBe("all 11 on the Floor →");
  expect(o.onFloor).toHaveBeenCalled();
});

test("all quiet: first two blocks hidden", () => {
  const d = sampleDay(NOW);
  d.warnings = [];
  d.runs = d.runs
    .filter((r) => r.position.stop === "stage")
    .slice(0, 1)
    .map((r) => ({ ...r, warnings: [] }));
  const { root } = mount(d, []);
  expect(q(root, ".yb-needs").hidden).toBe(true);
  expect(q(root, ".yb-off").hidden).toBe(true);
  expect(q(root, ".yb-sentence").textContent).toMatch(/all quiet$/);
  expect(q(root, ".yb-dot").dataset.tone).toBe("green");
});
