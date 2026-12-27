// @vitest-environment jsdom
import { expect, test, vi } from "vitest";
import { compareFixture } from "./fixture";
import { compare, makeDiffs, suggest, type Trial } from "./index";

const t = (o: Partial<Trial> = {}): Trial => ({
  id: "x",
  n: 1,
  workflow: "w",
  outcome: "landed",
  sec: 600,
  costUsd: 1,
  freshTokens: 1000,
  failedCommands: 0,
  attempts: 1,
  stages: [],
  ...o,
});
const mount = (d = compareFixture) => {
  const el = document.createElement("div");
  const onPick = vi.fn(),
    onOpen = vi.fn();
  const c = compare(el, d, { onPick, onOpen });
  return { el, c, onPick, onOpen };
};

test("suggest: landed, then fewer failed commands, then cost, ties none", () => {
  expect(suggest(t({ outcome: "failed" }), t())).toBe("b");
  expect(suggest(t({ failedCommands: 3 }), t({ failedCommands: 1 }))).toBe("b");
  expect(suggest(t({ costUsd: 2 }), t({ costUsd: 1 }))).toBe("b");
  expect(suggest(t(), t())).toBeNull();
  expect(suggest(t({ costUsd: null }), t({ costUsd: 1 }))).toBeNull();
});

test("makeDiffs rows, order and cap", () => {
  const d = makeDiffs(
    t({ sec: 600, costUsd: 0.4, filesChanged: 3, stages: [{ name: "Plan", state: "ok", sec: 1 }] }),
    t({ outcome: "failed", sec: 1080, costUsd: 0.59, filesChanged: 7, failedCommands: 2, attempts: 3, stages: [{ name: "Verify", state: "retried", sec: 1 }] }),
  );
  expect(d.map((x) => x.label)).toEqual(["Outcome", "Time", "Cost", "Stages", "Files", "Failed commands"]);
  expect(d[1]!.a).toBe("8m faster (A)");
  expect(d[2]!.a).toBe("$0.19 cheaper (A)");
  expect(d[3]!.a).toContain("B retried Verify twice");
  expect(d[4]!.a).toBe("3 changed");
  expect(makeDiffs(t(), t())).toEqual([]);
  expect(makeDiffs(t(), t({ sec: 5 })).length).toBeLessThanOrEqual(6);
});

test("renders both columns with bars on one shared scale", () => {
  const { el } = mount();
  expect(el.querySelectorAll(".ycmp-col").length).toBe(2);
  expect(el.textContent).toContain("Fix retry backoff · case c-7f3a · same start ✓");
  expect(el.textContent).toContain("✅ Landed");
  expect(el.textContent).toContain("❌ Failed at Verify");
  const w = (side: string, i: number) => (el.querySelectorAll(`[data-side=${side}] .ycmp-m`)[i - 1]!.querySelector(".ycmp-bar i") as HTMLElement).style.width;
  expect(w("b", 1)).toBe("100%");
  expect(parseFloat(w("a", 1))).toBeCloseTo((14 / 22) * 100, 1);
  expect(w("b", 2)).toBe("100%");
  expect(el.querySelector("[data-side=a] .ycmp-m .ycmp-best")).not.toBeNull();
});

test("unknown cost shows ? and no bar", () => {
  const { el } = mount({ ...compareFixture, a: { ...compareFixture.a, costUsd: null } });
  const row = el.querySelectorAll("[data-side=a] .ycmp-m")[1]!;
  expect(row.textContent).toContain("?");
  expect(row.querySelector(".ycmp-bar i")).toBeNull();
});

test("drift banner replaces 'same start'", () => {
  const { el } = mount({ ...compareFixture, b: { ...compareFixture.b, drift: "main moved" } });
  expect(el.textContent).toContain("Starts differ: main moved. Not a fair comparison.");
  expect(el.textContent).not.toContain("same start");
});

test("running disables pick with a visible reason", () => {
  const { el, onPick } = mount({ ...compareFixture, b: { ...compareFixture.b, outcome: "running" } });
  const btn = el.querySelector(".ycmp-pick") as HTMLButtonElement;
  expect(btn.disabled).toBe(true);
  expect(btn.title).toBe("B still running");
  expect(el.textContent).toContain("B still running");
  btn.click();
  expect(onPick).not.toHaveBeenCalled();
});

test("suggested winner is filled; pick and undo are intents", () => {
  const { el, c, onPick, onOpen } = mount();
  expect((el.querySelector("[data-side=a] .ycmp-pick") as HTMLElement).dataset.primary).toBe("1");
  expect((el.querySelector("[data-side=b] .ycmp-pick") as HTMLElement).dataset.primary).toBeUndefined();
  (el.querySelector("[data-side=a] .ycmp-pick") as HTMLElement).click();
  expect(onPick).toHaveBeenCalledWith("run-41");
  (el.querySelector("[data-side=b] .ycmp-open") as HTMLElement).click();
  expect(onOpen).toHaveBeenCalledWith("run-42");
  c.update({ ...compareFixture, winner: "a" });
  expect(el.textContent).toContain("A picked · Undo");
  expect((el.querySelector("[data-side=b]") as HTMLElement).dataset.dim).toBe("1");
  (el.querySelector(".ycmp-undo") as HTMLElement).click();
  expect(onPick).toHaveBeenLastCalledWith("");
});

test("empty diffs", () => {
  const { el } = mount({ ...compareFixture, diffs: [] });
  expect(el.textContent).toContain("No meaningful difference.");
});
