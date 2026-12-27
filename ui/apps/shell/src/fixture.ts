import { SLOT_NODE, type CostRow, type HoldQuestion, type JournalEntry, type RunCard } from "@yose/contract";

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
