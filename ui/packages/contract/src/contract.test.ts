import { expect, test } from "vitest";
import { laneOf, project, SLOT_NODE, totalSpent } from "./index";

test("totalSpent keeps unknown usage apart from zero", () => {
  expect(totalSpent([{ run: "a", spent: 1.5 }, { run: "b", spent: null }, { run: "c", spent: 0 }])).toEqual({ known: 1.5, unknown: 1 });
});

const fp = (stage: string) => ({ stage, version: "v", input: "x" });
test("project orders by time, counts attempts, marks failure", () => {
  const ev = project([
    { run: "r", fingerprint: fp("gate"), value: JSON.stringify({ ok: false, output: "FAIL a\nFAIL b" }), at: 3 },
    { run: "r", fingerprint: fp("gate"), value: JSON.stringify({ ok: true, output: "ok" }), at: 4 },
    { run: "r", fingerprint: fp(SLOT_NODE), value: "slot-1", at: 1 },
  ]);
  expect(ev[0]).toMatchObject({ type: "system", text: "leased slot-1" });
  expect(ev.filter((e) => e.type === "error")).toHaveLength(2);
  expect(ev.filter((e) => e.type === "tool").map((e) => e.text)).toEqual(["gate (attempt 1)", "gate (attempt 2)"]);
});
test("odd value becomes a system line", () => {
  expect(project([{ run: "r", fingerprint: fp("n"), value: "not json", at: 1 }])[0].type).toBe("system");
});
test("lane", () => { expect(laneOf("stuck")).toBe("hold"); expect(laneOf("done")).toBe("done"); });
