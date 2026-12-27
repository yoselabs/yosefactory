// @vitest-environment jsdom
import type { RunStatus } from "@yose/contract";
import { expect, test } from "vitest";
import { fmtCount, fmtDuration, status } from "./index";

const s: RunStatus = {
  harness: "claude-code", model: "opus", license: "work", startedAt: 0, lastEventAt: 100,
  running: { text: "pytest", startedAt: 90 },
  turns: { last: 4, median: 6 }, tokens: { input: 1000, output: 500, cacheRead: 8000, cacheCreate: 1000 },
  commands: { total: 10, failed: 4 }, costUsd: 1.234, compactions: 3, context: { used: 180_000, max: 200_000 },
  quota: { label: "work", remaining: 5, total: 100 },
};

test("formats", () => {
  expect(fmtDuration(75)).toBe("1m 15s");
  expect(fmtDuration(3900)).toBe("1h 05m");
  expect(fmtCount(1500)).toBe("1.5k");
  expect(fmtCount(null)).toBe("?");
});

test("shows health, running command, failures, cache ratio, context share and quota with exact numbers in tooltips", () => {
  const el = document.createElement("div");
  const bar = status(el, s, { compact: false });
  bar.tick(110);
  expect(el.dataset.health).toBe("working");
  expect(el.textContent).toContain("running pytest · 20s");
  expect(el.textContent).toContain("❌ 4/10");
  expect(el.querySelector('[data-tone="bad"]')).not.toBeNull();
  expect(el.textContent).toContain("cached 80%");
  expect(el.querySelector<HTMLElement>(".ys-meter")!.title).toBe("context window: 180000 of 200000 tokens");
  expect(el.textContent).toContain("work 5%");
  bar.tick(500);
  expect(el.dataset.health).toBe("stuck");
  expect(el.textContent).toContain("maybe stuck");
});

test("unknown numbers show ? and never 0", () => {
  const el = document.createElement("div");
  status(el, { ...s, costUsd: null,  tokens: { input: null, output: null, cacheRead: null, cacheCreate: null }, context: { used: null, max: null }, quota: undefined }, { compact: false }).tick(110);
  expect(el.textContent).toContain("$?");
  expect(el.textContent).toContain("? in · ? out · cached ?");
  expect(el.textContent).toContain("ctx ?");
});

test("compact by default: essentials only, details on click", () => {
  const el = document.createElement("div");
  const bar = status(el, s);
  bar.tick(110);
  expect(el.textContent).toContain("❌ 4/10");
  expect(el.textContent).toContain("ctx 90%");
  expect(el.textContent).not.toContain("cached");
  el.querySelector<HTMLButtonElement>(".ys-more")!.click();
  expect(el.textContent).toContain("cached 80%");
});
