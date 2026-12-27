// @vitest-environment jsdom
import { sampleDay } from "@yose/briefing";
import type { RunLine } from "@yose/contract";
import { expect, test, vi } from "vitest";
import { timeline } from "./index";
import { axisTicks, laneBar, pct, span } from "./lane";

const NOW = Math.floor(new Date(2026, 5, 1, 9, 0, 0).getTime() / 1000);
const mount = (o: Partial<Parameters<typeof timeline>[1]> = {}) => {
  const el = document.createElement("div");
  const onOpen = vi.fn();
  const onPlan = vi.fn();
  const t = timeline(el, { onOpen, onPlan, now: () => NOW, ...o });
  t.update(sampleDay(NOW));
  return { el, t, onOpen, onPlan };
};
const ids = (el: HTMLElement) => [...el.querySelectorAll<HTMLElement>(".yt-run")].map((r) => r.dataset.run);
const AX = { from: 1000, to: 2000, now: 1800 };
const run = (o: Partial<RunLine>): RunLine => ({
  id: "r",
  ticket: { id: "T", title: "t" },
  workflow: {
    name: "w",
    version: 1,
    isDefault: true,
    stages: [
      { id: "a", label: "A" },
      { id: "b", label: "B" },
    ],
  },
  position: { stop: "stage", attempt: 1, since: 0 },
  activeSec: null,
  freshTokens: null,
  costUsd: null,
  ...o,
});

test("percent math: clip to the window, started before it, running ends at now", () => {
  expect(pct(1500, AX)).toBe(50);
  expect(span(1200, 1300, AX)).toEqual({ left: 20, width: 10 });
  expect(span(500, 1100, AX)).toEqual({ left: 0, width: 10 });
  expect(span(1900, 2500, AX)).toEqual({ left: 90, width: 10 });
  expect(span(100, 900, AX)).toBeNull();
  const bar = laneBar(run({ stagesUsed: [{ stage: "a", attempt: 1, state: "running", from: 1400, activeSec: 0, freshTokens: null, costUsd: null }] }), AX);
  const seg = bar.querySelector<HTMLElement>(".yt-seg")!;
  expect(seg.style.left).toBe("40%");
  expect(seg.style.width).toBe("40%");
});

test("a repeated stage is a new notched segment with its attempt; silence stops the bar and tails to now", () => {
  const u = (attempt: number, from: number, to?: number) => ({
    stage: "a",
    attempt,
    state: to ? ("failed" as const) : ("running" as const),
    from,
    to,
    activeSec: 0,
    freshTokens: null,
    costUsd: null,
  });
  const bar = laneBar(run({ stagesUsed: [u(1, 1000, 1200), u(2, 1200)], waits: [{ kind: "silent", from: 1500 }] }), AX);
  const segs = [...bar.querySelectorAll<HTMLElement>(".yt-seg")];
  expect(segs.map((s) => s.textContent)).toEqual(["a", "a²"]);
  expect(segs[1]!.classList.contains("yt-notch")).toBe(true);
  expect(segs[1]!.style.width).toBe("30%"); // stops at 1500, not now
  const tail = bar.querySelector<HTMLElement>('.yt-wait[data-kind="silent"]')!;
  expect([tail.style.left, tail.style.width]).toEqual(["50%", "30%"]);
});

test("waits: cold start hatched with duration on fresh, answer carries ❓, quota ends at the wake time", () => {
  const bar = laneBar(
    run({
      mode: "fresh",
      waits: [
        { kind: "setup", from: 1000, to: 1120 },
        { kind: "answer", from: 1200 },
        { kind: "quota", from: 1300 },
      ],
    }),
    { ...AX, wakeAt: 1600 },
  );
  const w = (k: string) => bar.querySelector<HTMLElement>(`.yt-wait[data-kind="${k}"]`)!;
  expect(w("setup").textContent).toBe("2m");
  expect(w("answer").textContent).toBe("❓");
  expect(w("quota").style.width).toBe("30%");
});

test("expectation outline with p90 tick; overflow amber past p90 and red past 2x; none without a baseline", () => {
  const bl = { basis: "version" as const, n: 5, run: { activeSec: { p50: 200, p90: 300 } }, stages: {} };
  const bar = laneBar(run({ startedAt: 1000, expectedEndAt: 1200, baseline: bl }), AX);
  expect(bar.querySelector<HTMLElement>(".yt-usual")!.style.width).toBe("20%");
  expect(bar.querySelector<HTMLElement>(".yt-p90")!.style.left).toBe("30%");
  const over = [...bar.querySelectorAll<HTMLElement>(".yt-over")];
  expect(over.map((o) => o.dataset.level)).toEqual(["warn", "bad"]);
  expect([over[0]!.style.left, over[0]!.style.width]).toEqual(["30%", "10%"]); // 1300..1400
  expect(over[1]!.style.left).toBe("40%"); // 2x = 1400
  const none = laneBar(run({ startedAt: 1000, expectedEndAt: 1200 }), AX);
  expect(none.querySelector(".yt-usual,.yt-p90,.yt-over")).toBeNull();
});

test("axis ticks are hour labels inside the window", () => {
  const t = axisTicks(NOW - 3 * 3600, NOW + 3600);
  expect(t.map((x) => x.label)).toEqual(["06:00", "07:00", "08:00", "09:00", "10:00"]);
});

test("rows are grouped slot pool then fresh sandboxes, with a free slot showing why", () => {
  const { el } = mount();
  const heads = [...el.querySelectorAll(".yt-gh")].map((h) => h.textContent);
  expect(heads[0]).toBe("♨️ Slot pool · 5 slots");
  expect(heads[1]).toMatch(/^📦 Fresh sandboxes · 2 live/);
  expect(ids(el).length).toBe(6);
  expect(ids(el).slice(-2)).toEqual(["shf-644", "shf-646"]);
  const free = el.querySelector(".yt-freerow")!;
  expect(free.textContent).toContain("free");
  expect(free.textContent).toContain("next OGY-215 waits for 🟢 Pro");
  expect(el.querySelector(".yt-counts")!.textContent).toContain("1 free");
  expect(el.querySelector(".yt-queue")!.textContent).toContain("SHF-651 (slot) 🛫");
  expect(el.querySelectorAll(".yt-landed").length).toBe(2); // the default 2h window drops the ones that landed earlier
});

test("only off keeps warnings and answers; plan chip filters and calls onPlan, second click clears", () => {
  const { el, onPlan } = mount();
  el.querySelector<HTMLElement>(".yt-only")!.click();
  expect(ids(el).sort()).toEqual(["ogy-207", "shf-641", "tdp-58"]);
  expect(el.querySelector(".yt-freerow")).toBeNull();
  el.querySelector<HTMLElement>(".yt-only")!.click();
  el.querySelector<HTMLElement>('[data-plan="max"]')!.click();
  expect(onPlan).toHaveBeenLastCalledWith("max");
  expect(ids(el).sort()).toEqual(["shf-641", "tdp-58"]);
  el.querySelector<HTMLElement>('[data-plan="max"]')!.click();
  expect(onPlan).toHaveBeenLastCalledWith(null);
  expect(ids(el).length).toBe(6);
});

test("intents: row, bar segment with stage and attempt, warning emoji", () => {
  const { el, onOpen } = mount();
  const row = el.querySelector<HTMLElement>('.yt-run[data-run="ogy-207"]')!;
  row.click();
  expect(onOpen).toHaveBeenLastCalledWith("ogy-207");
  const seg = [...row.querySelectorAll<HTMLElement>(".yt-seg")].find((s) => s.dataset.attempt === "2")!;
  seg.click();
  expect(onOpen).toHaveBeenLastCalledWith("ogy-207", { stage: "fix", attempt: 2 });
  row.querySelector<HTMLElement>('[data-warning="w-stuck"]')!.click();
  expect(onOpen).toHaveBeenLastCalledWith("ogy-207", { warning: "w-stuck" });
  expect(onOpen).toHaveBeenCalledTimes(3);
});

test("presets change the axis; tick moves the now-line; unit toggle", () => {
  let n = NOW;
  const { el, t } = mount({ now: () => n });
  const nowAt = () => el.querySelector<HTMLElement>(".yt-run .yt-now")!.style.left;
  expect(nowAt()).toBe("80%");
  const ticks = () => el.querySelectorAll(".yt-axis .yt-tick").length;
  const t3 = ticks();
  el.querySelector<HTMLElement>('[data-preset="1h"]')!.click();
  expect(ticks()).not.toBe(t3);
  expect(el.querySelector('[data-preset="1h"]')!.getAttribute("aria-pressed")).toBe("true");
  el.querySelector<HTMLElement>('[data-preset="12h"]')!.click();
  const seg = el.querySelector<HTMLElement>('.yt-run[data-run="ogy-207"] .yt-seg')!;
  expect(parseFloat(seg.style.width)).toBeLessThan(20);
  n += 600;
  const before = el.querySelector<HTMLElement>('.yt-run[data-run="tdp-58"] .yt-seg[data-attempt="3"]')!.style.width;
  t.tick();
  expect(el.querySelector<HTMLElement>('.yt-run[data-run="tdp-58"] .yt-seg[data-attempt="3"]')!.style.width).not.toBe(before);
  el.querySelector<HTMLElement>(".yt-unit")!.click();
  expect(el.querySelector(".yt-unit")!.textContent).toBe("$");
});
