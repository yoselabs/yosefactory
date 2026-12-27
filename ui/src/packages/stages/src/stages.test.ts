// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test, vi } from "vitest";
import { failedFixture, stagesFixture } from "./fixture";
import { runPlace, stages } from "./index";

const mk = (list = stagesFixture, selected?: string | null) => {
  const root = document.createElement("div");
  const onSelect = vi.fn();
  const api = stages(root, { stages: list, selected, onSelect });
  const chips = () => [...root.querySelectorAll<HTMLButtonElement>(".ys2-chip")];
  const detail = () => root.querySelector(".ys2-detail")!.textContent;
  return { root, onSelect, api, chips, detail };
};

test("marks and attempt counts", () => {
  const { chips } = mk();
  expect(chips().map((c) => c.textContent)).toEqual(["✓Reproduce", "✗→…Proof", "◐Fix·2", "○Check", "○Publish"]);
  expect(chips().every((c) => c.title && c.hasAttribute("aria-pressed"))).toBe(true);
});

test("back state shows the return mark", () => {
  const { chips } = mk([{ id: "a", label: "Fix", state: "back", attempts: 1 }]);
  expect(chips()[0]!.textContent).toBe("↩Fix");
});

test("default detail is the running stage", () => {
  expect(mk().detail()).toBe("Fix · try 2 · 3m13s · $0.74 · retrying after a failed check");
});

test("default falls back to the last stage when nothing runs", () => {
  const list = stagesFixture.map((s) => ({ ...s, state: "done" as const }));
  expect(mk(list).detail()).toContain("Publish");
});

test("a failed stage forces the detail line and goes red", () => {
  const { detail, chips } = mk(failedFixture, "reproduce");
  expect(detail()).toBe("Check failed · arch: required check skipped");
  expect(chips()[3]!.dataset.state).toBe("failed");
});

test("proof states", () => {
  const p = (before: boolean | null, after: boolean | null) =>
    mk([{ id: "proof", label: "Proof", state: "done", attempts: 1, proof: { before, after } }], "proof");
  const a = p(true, true);
  expect(a.chips()[0]!.textContent).toBe("✓Proof");
  expect(a.detail()).toBe("Test fails before the fix ✓ · passes after ✓");
  const b = p(true, null);
  expect(b.chips()[0]!.textContent).toBe("✗→…Proof");
  expect(b.chips()[0]!.dataset.tone).toBeUndefined();
  expect(b.detail()).toBe("Test fails before the fix ✓ · passes after …");
  const c = p(false, null);
  expect(c.chips()[0]!.textContent).toBe("?Proof");
  expect(c.chips()[0]!.dataset.tone).toBe("bad");
  expect(c.detail()).toBe("Test passed before the fix: not a reproduction ✗");
});

test("click selects, shows pill, pill and second click clear", () => {
  const { chips, onSelect, root } = mk();
  chips()[2]!.click();
  expect(onSelect).toHaveBeenLastCalledWith("fix");
  expect(chips()[2]!.getAttribute("aria-pressed")).toBe("true");
  const pill = root.querySelector<HTMLButtonElement>(".ys2-pill")!;
  expect(pill.textContent).toBe("Fix only ✕");
  pill.click();
  expect(onSelect).toHaveBeenLastCalledWith(null);
  expect(root.querySelector(".ys2-pill")).toBeNull();
  chips()[2]!.click();
  chips()[2]!.click();
  expect(onSelect).toHaveBeenLastCalledWith(null);
});

test("clicking a failed chip selects it", () => {
  const { chips, onSelect } = mk(failedFixture);
  chips()[3]!.click();
  expect(onSelect).toHaveBeenCalledWith("check");
});

test("update and select", () => {
  const { api, chips, root } = mk();
  api.select("check");
  expect(root.querySelector(".ys2-pill")!.textContent).toBe("Check only ✕");
  api.update(failedFixture);
  expect(chips()[3]!.dataset.state).toBe("failed");
});

test("narrow container css rule exists", () => {
  const css = readFileSync(fileURLToPath(import.meta.url).replace(/[^/]+$/, "stages.css"), "utf8");
  expect(css).toMatch(/@container ys2 \(max-width:\s*479px\)/);
});

test("runPlace variants and tooltips", () => {
  const d = runPlace({ where: "direct", source: "default", ok: true });
  expect(d.textContent).toBe("direct");
  expect(d.title).toBe("Runs on this PC as you, no sandbox. Default: this project has no yose.toml setting.");
  expect(runPlace({ where: "direct", source: "yose.toml", ok: true }).title).toBe("Runs on this PC as you, no sandbox. Set by yose.toml.");
  const c = runPlace({ where: "direct", source: "default", ok: true }, { compact: true });
  expect(c.hidden).toBe(true);
  expect(c.textContent).toBe("");
  const s = runPlace({ where: "sandbox", source: "yose.toml", ok: true });
  expect(s.textContent).toBe("sandbox");
  expect(s.title).toBe("Agent commands run in a sandbox. Set by yose.toml on the base branch. The check step still runs directly.");
  const f = runPlace({ where: "sandbox", source: "yose.toml", ok: false });
  expect(f.textContent).toBe("sandbox ✗");
  expect(f.title).toBe("Sandbox could not start, so the run stopped. Nothing ran outside it.");
});
