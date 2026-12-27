// @vitest-environment jsdom
import { beforeEach, expect, test, vi } from "vitest";
import { transcript } from "./index";

beforeEach(() => { vi.stubGlobal("requestAnimationFrame", (f: () => void) => { f(); return 0; }); });

test("keeps at most max lines, dropping the oldest", () => {
  const el = document.createElement("div");
  const t = transcript(el, { max: 3 });
  for (let i = 0; i < 5; i++) t.push({ type: "assistant", text: `l${i}` });
  expect(el.textContent).toBe("l2l3l4");
});
test("paused lines wait, then appear on resume", () => {
  const el = document.createElement("div");
  const t = transcript(el);
  t.pause(true);
  t.push({ type: "system", text: "x" });
  expect(el.childElementCount).toBe(0);
  t.pause(false);
  expect(el.childElementCount).toBe(1);
});
test("clicking a tool line collapses its output; filter hides results", () => {
  const el = document.createElement("div");
  const t = transcript(el);
  t.push({ type: "tool", text: "ls" });
  t.push({ type: "result", text: "a" });
  el.querySelector<HTMLElement>(".yt-tool")!.click();
  expect(el.querySelector<HTMLElement>(".yt-res")!.hidden).toBe(true);
  el.querySelector<HTMLElement>(".yt-tool")!.click();
  t.filter("no-res");
  expect(el.querySelector<HTMLElement>(".yt-res")!.hidden).toBe(true);
});
