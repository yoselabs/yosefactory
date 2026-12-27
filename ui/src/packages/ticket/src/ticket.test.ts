// @vitest-environment jsdom
import type { Ticket } from "@yose/contract";
import { expect, test } from "vitest";
import { ticket } from "./index";

const t: Ticket = {
  id: "yef.2",
  title: "Cap outbox retries",
  status: "in progress",
  description: "Retries are unbounded.",
  acceptance: [
    { text: "cap is configurable", done: true },
    { text: "test covers the cap", done: false },
  ],
  labels: ["outbox"],
  blockedBy: ["yef.1"],
  links: [
    { title: "PR 40", url: "https://github.com/x/y/pull/40" },
    { title: "bad", url: "javascript:alert(1)" },
  ],
};

test("shows what we are doing first, then how we will know it is done", () => {
  const el = document.createElement("div");
  ticket(el, t);
  const kids = [...el.children].map((c) => c.className);
  expect(kids.slice(0, 3)).toEqual(["yk-head", "yk-title", "yk-desc"]);
  expect(el.textContent).toContain("Done when (1 of 2)");
  expect(el.textContent).toContain("☑ cap is configurable");
  expect(el.textContent).toContain("☐ test covers the cap");
  expect(el.textContent).toContain("Blocked by yef.1");
});

test("only http(s) links are drawn", () => {
  const el = document.createElement("div");
  ticket(el, t);
  const hrefs = [...el.querySelectorAll("a")].map((a) => a.getAttribute("href"));
  expect(hrefs).toEqual(["https://github.com/x/y/pull/40"]);
});
