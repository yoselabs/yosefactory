// @vitest-environment jsdom
import { expect, test, vi } from "vitest";
import { hold } from "./index";

const q = { id: "Q1", run: "T-104", prompt: "Which profile?", options: ["strict", "loose"] };

test("option click reports an intent and does not mark answered", () => {
  const el = document.createElement("div");
  const onAnswer = vi.fn();
  hold(el, { questions: [q], onAnswer });
  el.querySelector("button")!.click();
  expect(onAnswer).toHaveBeenCalledWith(q, "strict");
  expect(el.textContent).not.toContain("answered");
});

test("answered question shows its answer and sorts after open ones", () => {
  const el = document.createElement("div");
  const h = hold(el, { questions: [{ ...q, answer: "loose" }, { ...q, id: "Q2" }], onAnswer: () => {} });
  expect(el.firstElementChild!.getAttribute("data-id")).toBe("Q2");
  h.update([{ ...q, answer: "x" }]);
  expect(el.textContent).toContain("answered: x");
});
