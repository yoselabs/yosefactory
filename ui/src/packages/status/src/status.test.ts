// @vitest-environment jsdom
import type { RunStatus } from "@yose/contract";
import { expect, test } from "vitest";
import { doing, fmtCount, fmtDuration, status } from "./index";

const s: RunStatus = {
  harness: "claude-code",
  model: "opus",
  license: "work",
  startedAt: 0,
  lastEventAt: 100,
  running: { text: "pytest", startedAt: 90 },
  turns: { last: 4, median: 6 },
  tokens: { input: 1000, output: 500, cacheRead: 8000, cacheCreate: 1000 },
  commands: {
    total: 10,
    failed: 4,
    failures: [
      { text: "pytest -x", at: 50, exit: 1 },
      { text: "just check", at: 80, exit: 2, note: "arch skipped" },
    ],
  },
  costUsd: 1.234,
  compactions: 3,
  context: { used: 180_000, max: 200_000 },
  quota: [{ label: "work", remaining: 5, total: 100 }],
};

test("formats", () => {
  expect(fmtDuration(75)).toBe("1m 15s");
  expect(fmtDuration(3900)).toBe("1h 05m");
  expect(fmtCount(1500)).toBe("1.5k");
  expect(fmtCount(null)).toBe("?");
});

test("one sentence says what it is doing now", () => {
  expect(doing(s, 110, "working")).toBe("Running pytest for 20s");
  expect(doing({ ...s, running: undefined }, 110, "working")).toBe("Waiting for the model for 10s");
  expect(doing(s, 110, "blocked")).toBe("Waiting for your answer");
});

test("health, sentence and context are visible; the rest is behind the problems button and 'all numbers'", () => {
  const el = document.createElement("div");
  const bar = status(el, s);
  bar.tick(110);
  expect(el.dataset.health).toBe("working");
  expect(el.querySelector(".ys-now")!.textContent).toBe("Running pytest for 20s");
  expect(el.querySelector<HTMLElement>(".ys-meter")!.textContent).toContain("90%");
  expect(el.querySelector<HTMLElement>(".ys-meter")!.title).toBe("context window: 180000 of 200000 tokens");
  expect(el.textContent).not.toContain("cache"); // the detail numbers wait behind the arrow
  expect(el.querySelector(".ys-problems")).toBeNull();
  const warn = el.querySelector<HTMLButtonElement>(".ys-warn")!;
  expect(warn.textContent).toBe("⚠ 2"); // failed commands, quota (context at 90% is not past the edge)
  warn.click();
  expect(el.querySelector(".ys-problems")!.textContent).toContain("4 of 10 commands failed");
  expect(el.querySelector(".ys-problems")!.textContent).toContain("just check (exit 2) · arch skipped");
  el.querySelector<HTMLButtonElement>(".ys-more")!.click();
  expect(el.textContent).toContain("80% of input");
  expect(el.textContent).toContain("Left: work");
});

test("silence turns it quiet, then maybe stuck, and says so as a problem", () => {
  const el = document.createElement("div");
  const bar = status(el, { ...s, running: undefined });
  bar.tick(140);
  expect(el.dataset.health).toBe("quiet");
  bar.tick(300);
  expect(el.dataset.health).toBe("stuck");
  expect(el.textContent).toContain("Maybe stuck");
  el.querySelector<HTMLButtonElement>(".ys-warn")!.click();
  expect(el.querySelector(".ys-problems")!.textContent).toContain("No activity for a long time");
});

test("a calm run shows no problems; unknown numbers read ? and never 0", () => {
  const el = document.createElement("div");
  status(el, {
    ...s,
    commands: { total: 10, failed: 0 },
    compactions: 0,
    quota: undefined,
    costUsd: null,
    tokens: { input: null, output: null, cacheRead: null, cacheCreate: null },
    context: { used: null, max: null },
  }).tick(105);
  expect(el.querySelector<HTMLButtonElement>(".ys-warn")!.disabled).toBe(true);
  expect(el.textContent).toContain("$?");
  expect(el.querySelector(".ys-meter")!.textContent).toContain("?");
  expect(el.textContent).toContain("?");
});
