import { SLOT_NODE, type CostRow, type HoldQuestion, type JournalEntry, type RunCard, type RunStatus, type Ticket, type TranscriptEvent } from "@yose/contract";

/** A recorded run in the runner's journal shape (PR 40). Replaced by a live feed once the runner serves events. */
const fp = (stage: string) => ({ stage, version: "v1", input: "d" });
const ok = (output: string) => JSON.stringify({ ok: true, output });
const bad = (output: string) => JSON.stringify({ ok: false, output });

export const journal: JournalEntry[] = [
  { run: "T-101", fingerprint: fp(SLOT_NODE), value: "slot-1", at: 1 },
  { run: "T-101", fingerprint: fp("implement"), value: ok("patched core.py: max_retry = 5"), at: 2 },
  { run: "T-101", fingerprint: fp("gate"), value: bad("FAIL arch: required check skipped"), at: 3 },
  { run: "T-101", fingerprint: fp("implement"), value: ok("re-ran arch check"), at: 4 },
  { run: "T-101", fingerprint: fp("gate"), value: ok("ruff ok\npyright ok\npytest: 212 passed"), at: 5 },
];

const pass = (n: number): TranscriptEvent[] =>
  Array.from({ length: n }, (_, i) => ({ type: "result", text: `tests/unit/test_case_${i + 1}.py ... passed` }));

/**
 * Display-only extras the runner may emit later. A tool event with an `id` is updated by a later event with the same
 * id, which is how a running call gets its time, tokens and exit code.
 */
export const demoEvents: TranscriptEvent[] = [
  { type: "tool", text: 'rg -n "max_retry" packages/any-outbox/src', id: "c1" },
  { type: "result", text: "src/any_outbox/core.py:41:    max_retry = None" },
  { type: "tool", text: 'rg -n "max_retry" packages/any-outbox/src', id: "c1", ok: true, ms: 320, tokens: 180, exit: 0 },
  { type: "tool", text: "pytest -x --maxfail=1 -k outbox_retry_cap_applies --durations=10 --tb=short -p no:cacheprovider /home/user/work/yosefactory/slots/slot-1/packages/any-outbox/tests/unit/test_retry_cap.py", id: "c2" },
  { type: "result", text: "1 passed in 0.4s" },
  { type: "tool", text: "pytest -x --maxfail=1 -k outbox_retry_cap_applies --durations=10 --tb=short -p no:cacheprovider /home/user/work/yosefactory/slots/slot-1/packages/any-outbox/tests/unit/test_retry_cap.py", id: "c2", ok: true, ms: 1800, tokens: 410, exit: 0 },
  { type: "tool", text: "just test", id: "c3" },
  ...pass(12),
  { type: "tool", text: "just test", id: "c3", ok: true, ms: 95_000, tokens: 5200, cost: 0.18, exit: 0 },
  { type: "subagent", id: "sub-1", text: "review the diff", status: "running", cost: 0.04 },
  { type: "tool", text: "git diff --stat main...HEAD", parent: "sub-1" },
  { type: "result", text: "core.py | 3 +++", parent: "sub-1" },
  { type: "assistant", text: "No blocking issues.", parent: "sub-1" },
  { type: "subagent", id: "sub-1", text: "review the diff", status: "done", cost: 0.11 },
  { type: "tool", text: "apply_patch core.py", id: "c4" },
  { type: "error", text: "arch: required check skipped" },
  { type: "tool", text: "apply_patch core.py", id: "c4", ok: false, ms: 900, exit: 1 },
  { type: "tool", text: "just check arch", id: "c5" },
  { type: "result", text: "arch: running…" },
];

export const baseStatus = (start: number): RunStatus => ({
  harness: "claude-code", model: "sonnet-5.5", license: "work login", startedAt: start - 600, lastEventAt: start,
  turns: { last: 4, median: 6 }, tokens: { input: 18_000, output: 6_400, cacheRead: 410_000, cacheCreate: 52_000 },
  commands: {
    total: 18, failed: 4,
    failures: [
      { text: "pytest tests/unit", at: 120, exit: 1, note: "2 tests failed" },
      { text: "just check", at: 240, exit: 2, note: "arch check skipped" },
      { text: "just check", at: 330, exit: 2, note: "arch check skipped" },
      { text: "apply_patch core.py", at: 400, exit: 1, note: "context did not match" },
    ],
  },
  costUsd: 0.42, budgetUsd: 2, sessionCostUsd: 3.18, compactions: 1,
  context: { used: 148_000, max: 200_000 }, quota: [{ label: "5-hour window", remaining: 61, total: 100, resetsAt: start + 5400 }, { label: "weekly window", remaining: 72, total: 100 }], activeSec: 480,
});

export const tickets: Record<string, Ticket> = {
  "T-101": {
    id: "yef.2", title: "Add retry cap to outbox", status: "in progress",
    description: "The outbox retries a failed effect forever. One bad effect can keep a slot busy all night. Give the retry count a ceiling, and make the ceiling configurable per outbox.",
    acceptance: [
      { text: "max_retry has a default of 5", done: true },
      { text: "exceeding it marks the effect failed, not pending", done: true },
      { text: "a test covers the cap", done: false },
      { text: "gate passes with no skipped required check", done: false },
    ],
    labels: ["outbox", "reliability"], blockedBy: [],
    links: [{ title: "PR 40: runtime defects", url: "https://github.com/yoselabs/yosefactory/pull/40" }],
  },
};

export const ticketFor = (c: RunCard): Ticket =>
  tickets[c.id] ?? { id: c.id, title: c.title, status: c.lane, description: "No description in the tracker yet.", acceptance: [] };

export const questions: HoldQuestion[] = [
  { id: "Q-1", run: "T-104", prompt: "Which sandbox profile should the worker run under?", options: ["strict", "network-off", "loose"] },
  { id: "Q-2", run: "T-102", prompt: "Gate failed twice with the same error. Retry or stop?", options: ["retry", "stop"] },
];

export const costs: CostRow[] = [
  { run: "T-101", spent: 0.42, budgetUsd: 2 },
  { run: "T-102", spent: 1.1, budgetUsd: 1 },
  { run: "T-103", spent: null },
  { run: "T-104", spent: 0.31, budgetUsd: 2 },
  { run: "T-099", spent: 2.76, budgetUsd: 3 },
];

export const cards: RunCard[] = [
  { id: "T-101", title: "Add retry cap to outbox", lane: "run", slot: "slot-1", cost: 0.42, budgetUsd: 2 },
  { id: "T-102", title: "Fix gate summary parser", lane: "gate", slot: "slot-2", cost: 1.1, budgetUsd: 1 },
  { id: "T-103", title: "Journal ordinal in fingerprint", lane: "ready", cost: null },
  { id: "T-104", title: "Which sandbox profile?", lane: "hold", cost: 0.31 },
  { id: "T-099", title: "Budget reserve/settle", lane: "done", cost: 2.76 },
];
