// @vitest-environment jsdom
import type { RunLine } from "@yose/contract";
import { afterEach, expect, test, vi } from "vitest";
import { sampleDay } from "./fixture";
import { ellipsis, runLine } from "./runline";

const NOW = 1_800_000_000;
const day = sampleDay(NOW);
const run = (id: string): RunLine => day.runs.find((r) => r.id === id)!;
const txt = (e: HTMLElement, c: string) => e.querySelector(c)?.textContent ?? "";
afterEach(() => vi.useRealTimers());

test("the track shows bookends, dots, attempt superscript and a went-back mark", () => {
  const e = runLine(run("ogy-207"), { now: NOW });
  expect(txt(e, ".yr-track")).toBe("⏳●↩◐²○○👀🚦✅");
  expect(txt(e, ".yr-stage")).toBe("fix²");
  expect(txt(e, ".yr-time")).toBe("41m ~25m");
});

test("a wait replaces the current dot", () => {
  expect(txt(runLine(run("shf-641"), { now: NOW }), ".yr-track")).toContain("❓");
  expect(txt(runLine(run("shf-646"), { now: NOW }), ".yr-track")).toContain("💤");
  const s = runLine(run("ogy-207"), { now: NOW, stuck: true });
  expect(txt(s, ".yr-track")).toContain("🧊");
  expect(txt(s, ".yr-state")).toBe("🧊");
});

test("long titles keep both ends", () => {
  expect(ellipsis("short title")).toBe("short title");
  const long = "put loses YAML comments on round trip and more";
  const e = ellipsis(long);
  expect(e.length).toBeLessThanOrEqual(28);
  expect(e).toContain("…");
  expect(e.startsWith("put loses")).toBe(true);
  expect(e.endsWith("more")).toBe(true);
  expect(txt(runLine({ ...run("ogy-207"), ticket: { id: "OGY-207", title: long } }, { now: NOW }), ".yr-title")).toBe(e);
});

test("version tag only when not the default, with the flask in an experiment", () => {
  expect(txt(runLine(run("ogy-207"), { now: NOW }), ".yr-ver")).toBe("");
  expect(txt(runLine(run("shf-644"), { now: NOW }), ".yr-ver")).toBe("🧪 bugfix@v4");
  const plain = { ...run("shf-644"), workflow: { ...run("shf-644").workflow, experiment: undefined } };
  expect(txt(runLine(plain, { now: NOW }), ".yr-ver")).toBe("bugfix@v4");
});

test("burn meter: ratio, ticks and heat only above 1.5x", () => {
  const hot = runLine(run("ogy-207"), { now: NOW });
  expect(txt(hot, ".yr-ratio")).toBe("2.3×");
  expect(hot.querySelectorAll(".yr-tick").length).toBe(2);
  expect(hot.querySelector<HTMLElement>(".yr-fill")!.style.width).toBe("100%");
  expect(hot.querySelector<HTMLElement>(".yr-burn")!.dataset.heat).toBe("hot");
  const calm = runLine(run("shf-644"), { now: NOW });
  expect(txt(calm, ".yr-ratio")).toBe("0.6×");
  expect(calm.querySelector<HTMLElement>(".yr-burn")!.dataset.heat).toBeUndefined();
});

test("no baseline: plain number with ~?", () => {
  const e = runLine({ ...run("ogy-207"), baseline: undefined }, { now: NOW });
  expect(txt(e, ".yr-burn")).toBe("412k ~?");
  expect(e.querySelector(".yr-bar")).toBeNull();
  expect(txt(e, ".yr-time")).toBe("41m");
});

test("hover card opens after 150 ms, on focus, and shows the stages and warnings", () => {
  vi.useFakeTimers();
  const e = runLine(run("ogy-207"), { now: NOW, warnings: day.warnings.filter((w) => w.run === "ogy-207") });
  document.body.append(e);
  e.dispatchEvent(new Event("mouseenter"));
  expect(e.querySelector(".yr-card")).toBeNull();
  vi.advanceTimersByTime(160);
  const c = e.querySelector<HTMLElement>(".yr-card")!;
  expect(c.hidden).toBe(false);
  expect(c.textContent).toContain("bugfix@v3 · ogy-2 ♨️ · ChatGPT Pro · codex-high");
  expect(c.textContent).toContain("reproduce ✓ 6m 38k");
  expect(c.textContent).toContain("fix ◐²");
  expect(c.textContent).toContain("gate ○");
  expect(c.textContent).toContain("🧊 OGY-207 silent 11m");
  e.dispatchEvent(new Event("mouseleave"));
  expect(c.hidden).toBe(true);
  e.dispatchEvent(new Event("focus"));
  expect(c.hidden).toBe(false);
});

test("clicking the line opens the run", () => {
  const onOpen = vi.fn();
  runLine(run("tdp-58"), { now: NOW, onOpen }).click();
  expect(onOpen).toHaveBeenCalledWith("tdp-58");
});
