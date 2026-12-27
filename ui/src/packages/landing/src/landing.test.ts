// @vitest-environment jsdom
import { expect, test, vi } from "vitest";
import { landingFixture, landingNow } from "./fixture";
import { type LandItem, type LandingState, landing } from "./index";

const mk = (extra: Partial<Parameters<typeof landing>[1]> = {}, state: LandingState = landingFixture) => {
  const root = document.createElement("div");
  const o = { onApprove: vi.fn(), onHold: vi.fn(), onUndo: vi.fn(), onOpen: vi.fn() };
  const api = landing(root, { ...state, now: landingNow, ...o, ...extra });
  return { root, api, ...o };
};
const q = (root: HTMLElement, sel: string) => root.querySelector(sel) as HTMLElement;
const btnByText = (root: HTMLElement, t: string) => [...root.querySelectorAll("button")].find((b) => b.textContent === t)!;

test("sections come in order: landing, queue, needs approval, sent back, landed", () => {
  const { root } = mk();
  const order = [...root.querySelectorAll(".yl-sec")].map((s) => s.firstElementChild!.textContent);
  expect(order).toEqual(["Landing", "Queue", "Needs your approval (1)", "Sent back (2)", "Landed today (3) ▸"]);
});

test("counts line", () => {
  const { root } = mk();
  expect(q(root, ".yl-counts").textContent).toBe("1 landing2 waiting1 held2 sent back");
  expect(q(root, ".yl-head").textContent).toBe("LANDING → main");
});

test("landed is collapsed until opened", () => {
  const { root } = mk();
  expect(root.querySelectorAll(".yl-landed .yl-row").length).toBe(0);
  btnByText(root, "Landed today (3) ▸").click();
  expect(root.querySelectorAll(".yl-landed .yl-row").length).toBe(3);
});

test("held row shows reason, age and buttons that fire intents with the item", () => {
  const { root, onApprove, onHold } = mk();
  const row = q(root, ".yl-held .yl-row");
  expect(row.textContent).toContain("held 12m");
  expect(row.textContent).toContain("head moved, approve again");
  btnByText(root, "Approve").click();
  expect(onApprove).toHaveBeenCalledWith(expect.objectContaining({ pr: 104, head: "c0ffee1234" }));
  btnByText(root, "Keep held").click();
  expect(onHold).toHaveBeenCalledWith(expect.objectContaining({ pr: 104 }));
  expect(root.querySelector(".yl-held")).not.toBeNull(); // nothing changes until update()
});

test("undo asks first, then fires only on Yes", () => {
  const { root, onUndo } = mk();
  btnByText(root, "Landed today (3) ▸").click();
  btnByText(root, "Undo").click();
  expect(onUndo).not.toHaveBeenCalled();
  expect(root.textContent).toContain("Revert a1b2c3d?");
  btnByText(root, "No").click();
  expect(onUndo).not.toHaveBeenCalled();
  btnByText(root, "Undo").click();
  btnByText(root, "Yes").click();
  expect(onUndo).toHaveBeenCalledWith(expect.objectContaining({ pr: 99 }));
});

test("undone rows are struck through and say undone", () => {
  const { root } = mk();
  btnByText(root, "Landed today (3) ▸").click();
  const row = q(root, '.yl-row[data-state="undone"]');
  expect(row.textContent).toContain("undone");
  expect(row.querySelector(".yl-struck")).not.toBeNull();
});

test("sent back: reason words, click expands detail, no buttons", () => {
  const { root } = mk();
  const row = q(root, '.yl-back .yl-row[data-pr="105"]');
  expect(row.textContent).toContain("conflict · 2 files");
  expect(row.querySelector("button")).toBeNull();
  expect(row.querySelector(".yl-detail")).toBeNull();
  row.click();
  expect(q(root, '.yl-back .yl-row[data-pr="105"] .yl-detail').textContent).toContain("runner.py");
  expect(q(root, '.yl-back .yl-row[data-pr="106"]').textContent).toContain("tests red");
});

test("base_red shows a banner above the queue", () => {
  const items: LandItem[] = [
    { pr: 1, title: "A", head: "aaaaaaa", state: "queued", position: 1, since: 0 },
    { pr: 2, title: "B", head: "bbbbbbb", state: "sent_back", since: 0, reason: "base_red" },
  ];
  const { root } = mk({}, { enabled: true, target: "main", items });
  const banner = q(root, ".yl-banner");
  expect(banner.textContent).toBe("main is red: nothing can land");
  expect(banner.compareDocumentPosition(q(root, ".yl-queue")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(root.textContent).toContain("main is red");
});

test("off and empty states", () => {
  const off = mk({}, { enabled: false, target: "main", items: landingFixture.items });
  expect(off.root.textContent).toContain("Landing is off. Nothing merges on your behalf.");
  expect(off.root.querySelector(".yl-sec")).toBeNull();
  const empty = mk({}, { enabled: true, target: "main", items: [] });
  expect(empty.root.textContent).toContain("Nothing waiting to land.");
  expect(empty.root.textContent).not.toContain("0 ");
  expect(empty.root.querySelector(".yl-sec")).toBeNull();
});

test("Enter on a row opens it", () => {
  const { root, onOpen } = mk();
  const row = q(root, '.yl-queue .yl-row[data-pr="102"]');
  expect(row.tabIndex).toBe(0);
  row.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ pr: 102 }));
});

test("update() re-renders; tick() refreshes ages", () => {
  let t = landingNow();
  const { root, api } = mk({ now: () => t });
  expect(q(root, ".yl-landing").textContent).toContain("landing 40s");
  t += 120;
  api.tick();
  expect(q(root, ".yl-landing").textContent).toContain("landing 2m");
  api.update({ ...landingFixture, items: landingFixture.items.filter((i) => i.state !== "held") });
  expect(root.querySelector(".yl-held")).toBeNull();
  expect(q(root, ".yl-counts").textContent).not.toContain("held");
});
