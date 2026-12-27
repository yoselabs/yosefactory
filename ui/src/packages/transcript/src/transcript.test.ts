// @vitest-environment jsdom
import { beforeEach, expect, test, vi } from "vitest";
import { inferKind, smartEllipsis, transcript } from "./index";

beforeEach(() => {
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => {
    f();
    return 0;
  });
});

test("keeps at most max lines, dropping the oldest", () => {
  const el = document.createElement("div");
  const t = transcript(el, { max: 3 });
  for (let i = 0; i < 5; i++) t.push({ type: "assistant", text: `l${i}` });
  expect([...el.querySelectorAll(".yt-ln")].map((n) => n.textContent).join("")).toBe("l2l3l4");
});
test("paused lines wait, then appear on resume", () => {
  const el = document.createElement("div");
  const t = transcript(el);
  t.pause(true);
  t.push({ type: "system", text: "x" });
  expect(el.querySelectorAll(".yt-ln")).toHaveLength(0);
  t.pause(false);
  expect(el.querySelectorAll(".yt-ln")).toHaveLength(1);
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

test("smartEllipsis keeps program and target, shortens long paths, leaves short text alone", () => {
  expect(smartEllipsis("ls -la")).toBe("ls -la");
  const long =
    "pytest -x --maxfail=1 -k some_long_filter_expression --durations=10 --tb=short -p no:cacheprovider /home/user/work/repo/tests/unit/test_outbox_retry.py";
  const out = smartEllipsis(long, 80);
  expect(out.length).toBeLessThanOrEqual(80);
  expect(out.startsWith("pytest")).toBe(true);
  expect(out.endsWith("…/unit/test_outbox_retry.py")).toBe(true);
  expect(out).toContain(" … ");
});
test("inferKind picks an action from the command", () => {
  expect(inferKind('rg -n "x" src')).toBe("search");
  expect(inferKind("just check")).toBe("test");
  expect(inferKind("apply_patch core.py")).toBe("edit");
  expect(inferKind("make build")).toBe("run");
});
test("long command gets a ⋯ button that shows the full text", () => {
  const el = document.createElement("div");
  const t = transcript(el, { ellipsisAt: 20 });
  const cmd = "curl -sS https://example.com/a/very/long/path/to/resource.json";
  t.push({ type: "tool", text: cmd });
  el.querySelector<HTMLElement>(".yt-more")!.click();
  expect(el.querySelector(".yt-cmd")!.textContent).toBe(cmd);
  expect(el.querySelector(".yt-icon")!.textContent).toContain("🌐");
});
test("subagent group is collapsed, nests its events and shows status and cost", () => {
  const el = document.createElement("div");
  const t = transcript(el);
  t.push({ type: "subagent", id: "s1", text: "review diff", status: "running", cost: 0.1 });
  t.push({ type: "assistant", text: "inner", parent: "s1" });
  t.push({ type: "subagent", id: "s1", text: "review diff", status: "done", cost: 0.25 });
  const g = el.querySelector(".yt-group")!;
  expect(g.querySelector<HTMLElement>(".yt-gbody")!.hidden).toBe(true);
  expect(g.querySelector(".yt-gbody")!.textContent).toBe("inner");
  expect(g.querySelector(".yt-ghead")!.textContent).toBe("🤖 review diff ✅ · $0.25");
  expect(el.querySelectorAll(".yt-group")).toHaveLength(1);
});

test("output past the cap collapses to a '… +N lines' marker that expands and folds back", () => {
  const el = document.createElement("div");
  const t = transcript(el, { head: 1, tail: 2 });
  t.push({ type: "tool", text: "ls" });
  for (let i = 0; i < 6; i++) t.push({ type: "result", text: `r${i}` });
  const marker = el.querySelector<HTMLElement>(".yt-moreln")!;
  expect(marker.textContent).toBe("… +3 lines");
  const visible = () => [...el.querySelectorAll<HTMLElement>(".yt-res")].filter((n) => !n.hidden).map((n) => n.textContent);
  expect(visible()).toEqual(["r0", "r4", "r5"]); // first line and the tail
  expect(marker.previousElementSibling!.textContent).toBe("r0"); // marker sits between them
  t.push({ type: "result", text: "r6" });
  expect(visible()).toEqual(["r0", "r5", "r6"]); // the tail follows the live output
  expect(marker.textContent).toBe("… +4 lines");
  marker.click();
  expect(visible()).toHaveLength(7);
  marker.click();
  expect(visible()).toEqual(["r0", "r5", "r6"]);
  t.push({ type: "tool", text: "ls" });
  t.push({ type: "result", text: "again" });
  expect(el.querySelectorAll(".yt-moreln")).toHaveLength(1);
});
test("hide output also hides the marker and extras", () => {
  const el = document.createElement("div");
  const t = transcript(el, { head: 1, tail: 1 });
  t.push({ type: "tool", text: "ls" });
  for (let i = 0; i < 4; i++) t.push({ type: "result", text: `r${i}` });
  t.filter("no-res");
  expect(el.querySelector<HTMLElement>(".yt-moreln")!.hidden).toBe(true);
  expect([...el.querySelectorAll<HTMLElement>(".yt-res")].every((n) => n.hidden)).toBe(true);
  t.filter("all");
  expect(el.querySelector<HTMLElement>(".yt-moreln")!.hidden).toBe(false);
  expect([...el.querySelectorAll<HTMLElement>(".yt-res")].filter((n) => !n.hidden)).toHaveLength(2);
});

test("focus mode folds the previous call to a one-line summary when the next one starts", () => {
  const el = document.createElement("div");
  const t = transcript(el, { focus: true });
  t.push({ type: "tool", text: "ls", ok: true, ms: 300 });
  t.push({ type: "result", text: "a" });
  t.push({ type: "result", text: "b" });
  t.push({ type: "tool", text: "pytest", ok: false, ms: 12000 });
  t.push({ type: "result", text: "FAILED" });
  const lines = [...el.querySelectorAll<HTMLElement>(".yt-ln")];
  expect(lines[0]!.querySelector(".yt-ms")!.textContent).toBe("300ms");
  expect(lines[0]!.querySelector(".yt-ok")!.textContent).toBe("✅");
  expect(lines[0]!.querySelector(".yt-sum")!.textContent).toBe(" · 2 lines");
  expect(lines[1]!.hidden && lines[2]!.hidden).toBe(true);
  expect(lines[3]!.querySelector(".yt-ms")!.textContent).toBe("12s");
  expect(lines[3]!.querySelector(".yt-ok")!.textContent).toBe("❌");
  expect(lines[4]!.hidden).toBe(false); // the live call keeps its output
  lines[0]!.click();
  expect(lines[1]!.hidden).toBe(false);
  expect(lines[0]!.querySelector(".yt-sum")).toBeNull();
});

test("a running call gets its end time later, by id; heavy calls are flagged and explain themselves on click", () => {
  const el = document.createElement("div");
  const t = transcript(el, { heavyMs: 30_000 });
  t.push({ type: "tool", text: "just test", id: "c1" });
  expect(el.querySelector(".yt-end")).toBeNull();
  t.push({ type: "result", text: "x" });
  t.push({ type: "tool", text: "just test", id: "c1", ok: true, ms: 95_000, tokens: 4200, cost: 0.12, exit: 0 });
  expect(el.querySelectorAll(".yt-tool")).toHaveLength(1);
  const line = el.querySelector<HTMLElement>(".yt-tool")!;
  expect(line.classList.contains("yt-heavy")).toBe(true);
  expect(line.querySelector(".yt-ms")!.textContent).toBe("1m35s");
  expect(line.querySelector(".yt-usd")!.textContent).toBe("$0.12");
  const d = line.querySelector<HTMLElement>(".yt-detail")!;
  expect(d.hidden).toBe(true);
  line.querySelector<HTMLElement>(".yt-end")!.click();
  expect(d.hidden).toBe(false);
  expect(d.textContent).toBe("took 1m 35s · 4,200 tokens · $0.12 · exit 0\njust test");
  expect(el.querySelector<HTMLElement>(".yt-res")!.hidden).toBe(false); // opening details does not fold the output
});

test("scrolling up stops following and shows how many new rows arrived; the pill returns to the bottom", () => {
  const el = document.createElement("div");
  Object.defineProperty(el, "scrollHeight", { value: 1000, configurable: true });
  Object.defineProperty(el, "clientHeight", { value: 200, configurable: true });
  const t = transcript(el);
  t.push({ type: "assistant", text: "a" });
  el.scrollTop = 0; // reader scrolled up
  el.dispatchEvent(new Event("scroll"));
  t.push({ type: "assistant", text: "b" });
  t.push({ type: "assistant", text: "c" });
  const jump = el.querySelector<HTMLElement>(".yt-jump")!;
  expect(jump.hidden).toBe(false);
  expect(jump.textContent).toBe("↓ 2 new");
  expect(el.lastElementChild).toBe(jump);
  jump.click();
  expect(jump.hidden).toBe(true);
  expect(el.scrollTop).toBe(1000);
});

test("each call shows the model's wait before it, the tokens of its turn, and the worst few stand out", () => {
  const el = document.createElement("div");
  const t = transcript(el);
  t.push({ type: "tool", text: "ls", id: "a", ts: 100, ok: true, ms: 1000 }); // ran 99..100
  t.push({ type: "tool", text: "pytest", id: "b", ts: 112 }); // started 12 s after the last ended
  t.push({ type: "tool", text: "pytest", id: "b", tok: { in: 12_400, cached: 40_000, out: 480 } });
  t.push({ type: "tool", text: "pytest", id: "b", ts: 140, ok: true, ms: 28_000 });
  const rows = el.querySelectorAll<HTMLElement>(".yt-tool");
  expect(rows[0]!.querySelector(".yt-lat")!.textContent).toBe(""); // nothing before the first call
  expect(rows[1]!.querySelector(".yt-lat")!.textContent).toBe("12s");
  expect(rows[1]!.querySelector(".yt-tok")!.textContent).toBe("13k");
  expect(rows[1]!.querySelector<HTMLElement>(".yt-tok")!.title).toBe("paid input 12400 · cached 40000 · output 480");
  expect(rows[1]!.querySelector(".yt-ms")!.textContent).toBe("28s"); // the end arrived after the tokens and did not erase them
  expect(rows[1]!.querySelector(".yt-lat")!.classList.contains("yt-worst")).toBe(true); // 12 s is over the 5 s floor
  expect(rows[1]!.querySelector(".yt-ms")!.classList.contains("yt-top")).toBe(true);
  expect(rows[0]!.querySelector(".yt-ms")!.classList.contains("yt-top")).toBe(false); // 1 s is under the floor
});

test("a divider marks what is new since the last look, with its steps and failures", () => {
  const el = document.createElement("div");
  const t = transcript(el, { newSince: 100 });
  t.push({ type: "tool", text: "old", id: "o", ts: 90, ok: true, ms: 1000 });
  t.push({ type: "tool", text: "ls", id: "a", ts: 110 });
  t.push({ type: "tool", text: "ls", id: "a", ts: 111, ok: false, ms: 1000, exit: 1 });
  t.push({ type: "tool", text: "just test", id: "b", ts: 120 });
  const d = el.querySelector(".yt-new")!;
  expect(d.textContent).toMatch(/^— new since \d\d:\d\d · 2 steps, 1 failed —$/);
  expect(el.querySelectorAll(".yt-new")).toHaveLength(1);
  expect(d.previousElementSibling!.textContent).toContain("old");
});

test("only() shows one stage's lines and keeps filtering lines that arrive later", () => {
  const el = document.createElement("div");
  const t = transcript(el);
  t.push({ type: "tool", text: "implement (attempt 1)", node: "implement" });
  t.push({ type: "result", text: "a" });
  t.push({ type: "tool", text: "gate (attempt 1)", node: "gate" });
  t.only("gate");
  const off = () => [...el.querySelectorAll<HTMLElement>(".yt-off")].map((n) => n.textContent);
  expect(off().join("|")).toContain("implement");
  expect(off().join("|")).not.toContain("gate");
  t.push({ type: "result", text: "later" }); // belongs to gate, the latest stage
  expect(off().join("|")).not.toContain("later");
  t.only(null);
  expect(el.querySelectorAll(".yt-off")).toHaveLength(0);
});
