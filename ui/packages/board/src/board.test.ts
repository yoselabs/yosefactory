// @vitest-environment jsdom
import { expect, test, vi } from "vitest";
import type { RunCard } from "@yose/contract";
import { board, type LaneDef } from "./index";

const lanes: LaneDef[] = [{ id: "ready", title: "Ready", color: "#888" }, { id: "run", title: "Running", color: "#00f" }];
const cards: RunCard[] = [{ id: "T-1", title: "a", lane: "ready", cost: null }];

test("renders unknown cost as $?, not $0", () => {
  const el = document.createElement("div");
  board(el, { lanes, cards });
  expect(el.textContent).toContain("$?");
  expect(el.textContent).not.toContain("$0");
});
test("arrow right moves the card and reports it", () => {
  const el = document.createElement("div");
  document.body.append(el);
  const onMove = vi.fn();
  board(el, { lanes, cards, onMove });
  el.querySelector<HTMLElement>(".yb-card")!.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight" }));
  expect(onMove).toHaveBeenCalledWith(expect.objectContaining({ id: "T-1", lane: "run" }), "ready", "run");
  expect(el.querySelector('[data-lane="run"] .yb-card')).not.toBeNull();
});
