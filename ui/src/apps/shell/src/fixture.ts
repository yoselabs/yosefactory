import {
  type CapacityLane,
  type CostRow,
  type FloorSlot,
  type HoldQuestion,
  type JournalEntry,
  type RunCard,
  type RunNeed,
  type RunStatus,
  SLOT_NODE,
  type Ticket,
  type TranscriptEvent,
} from "@yose/contract";
import type { RunPlace, Stage } from "@yose/stages";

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

const pass = (n: number): TranscriptEvent[] => Array.from({ length: n }, (_, i) => ({ type: "result", text: `tests/unit/test_case_${i + 1}.py ... passed` }));

/**
 * Display-only extras the runner may emit later. A tool event with an `id` is updated by a later event with the same
 * id, which is how a running call gets its time, tokens and exit code.
 */
export const demoEvents: TranscriptEvent[] = [
  { type: "tool", text: 'rg -n "max_retry" packages/any-outbox/src', id: "c1" },
  { type: "result", text: "src/any_outbox/core.py:41:    max_retry = None" },
  {
    type: "tool",
    text: 'rg -n "max_retry" packages/any-outbox/src',
    id: "c1",
    ok: true,
    ms: 320,
    tokens: 180,
    exit: 0,
    tok: { in: 3200, cached: 41_000, out: 140 },
  },
  {
    type: "tool",
    text: "pytest -x --maxfail=1 -k outbox_retry_cap_applies --durations=10 --tb=short -p no:cacheprovider /home/user/work/yosefactory/slots/slot-1/packages/any-outbox/tests/unit/test_retry_cap.py",
    id: "c2",
  },
  { type: "result", text: "1 passed in 0.4s" },
  {
    type: "tool",
    text: "pytest -x --maxfail=1 -k outbox_retry_cap_applies --durations=10 --tb=short -p no:cacheprovider /home/user/work/yosefactory/slots/slot-1/packages/any-outbox/tests/unit/test_retry_cap.py",
    id: "c2",
    ok: true,
    ms: 1800,
    tokens: 410,
    exit: 0,
    tok: { in: 1800, cached: 44_000, out: 310 },
  },
  { type: "tool", text: "just test", id: "c3" },
  ...pass(12),
  { type: "tool", text: "just test", id: "c3", ok: true, ms: 95_000, tokens: 5200, cost: 0.18, exit: 0, tok: { in: 24_000, cached: 21_000, out: 5200 } },
  { type: "subagent", id: "sub-1", text: "review the diff", status: "running", cost: 0.04 },
  { type: "tool", text: "git diff --stat main...HEAD", parent: "sub-1" },
  { type: "result", text: "core.py | 3 +++", parent: "sub-1" },
  { type: "assistant", text: "No blocking issues.", parent: "sub-1" },
  { type: "subagent", id: "sub-1", text: "review the diff", status: "done", cost: 0.11 },
  { type: "tool", text: "apply_patch core.py", id: "c4" },
  { type: "error", text: "arch: required check skipped" },
  { type: "tool", text: "apply_patch core.py", id: "c4", ok: false, ms: 900, exit: 1, tok: { in: 2100, cached: 52_000, out: 640 } },
  { type: "tool", text: "just check arch", id: "c5" },
  { type: "result", text: "arch: running…" },
];

export const baseStatus = (start: number): RunStatus => ({
  harness: "claude-code",
  model: "sonnet-5.5",
  license: "work login",
  startedAt: start - 600,
  lastEventAt: start,
  turns: { last: 4, median: 6 },
  tokens: { input: 18_000, output: 6_400, cacheRead: 410_000, cacheCreate: 52_000 },
  commands: {
    total: 18,
    failed: 4,
    failures: [
      { text: "pytest tests/unit", at: 120, exit: 1, note: "2 tests failed" },
      { text: "just check", at: 240, exit: 2, note: "arch check skipped" },
      { text: "just check", at: 330, exit: 2, note: "arch check skipped" },
      { text: "apply_patch core.py", at: 400, exit: 1, note: "context did not match" },
    ],
  },
  costUsd: 0.42,
  budgetUsd: 2,
  sessionCostUsd: 3.18,
  compactions: 1,
  context: { used: 148_000, max: 200_000 },
  quota: [
    { label: "5-hour window", remaining: 61, total: 100, resetsAt: start + 5400 },
    { label: "weekly window", remaining: 72, total: 100 },
  ],
  activeSec: 480,
});

const tickets: Record<string, Ticket> = {
  "T-101": {
    id: "yef.2",
    title: "Add retry cap to outbox",
    status: "in progress",
    description:
      "The outbox retries a failed effect forever. One bad effect can keep a slot busy all night. Give the retry count a ceiling, and make the ceiling configurable per outbox.",
    acceptance: [
      { text: "max_retry has a default of 5", done: true },
      { text: "exceeding it marks the effect failed, not pending", done: true },
      { text: "a test covers the cap", done: false },
      { text: "gate passes with no skipped required check", done: false },
    ],
    labels: ["outbox", "reliability"],
    blockedBy: [],
    links: [{ title: "PR 40: runtime defects", url: "https://github.com/yoselabs/yosefactory/pull/40" }],
  },
};

export const ticketFor = (c: RunCard): Ticket =>
  tickets[c.id] ?? { id: c.id, title: c.title, status: c.lane, description: "No description in the tracker yet.", acceptance: [] };

export const questions: HoldQuestion[] = [
  {
    id: "Q-1",
    run: "T-104",
    prompt: "Which sandbox profile should the worker run under?",
    options: ["strict", "network-off", "loose"],
    since: Date.now() / 1000 - 900,
  },
];

export const costs: CostRow[] = [
  { run: "T-101", spent: 0.42, budgetUsd: 2 },
  { run: "T-102", spent: 1.1, budgetUsd: 1 },
  { run: "T-103", spent: null },
  { run: "T-104", spent: 0.31, budgetUsd: 2 },
  { run: "T-099", spent: 2.76, budgetUsd: 3 },
];

const T0 = Date.now() / 1000;

export const cards: RunCard[] = [
  {
    id: "T-101",
    title: "Add retry cap to outbox",
    lane: "run",
    slot: "slot-1",
    cost: 0.42,
    budgetUsd: 2,
    health: "working",
    elapsedSec: 600,
    failed: 1,
    attention: [{ kind: "failure", at: T0 - 300 }],
  },
  { id: "T-102", title: "Fix gate summary parser", lane: "gate", slot: "slot-2", cost: 1.1, budgetUsd: 1, health: "working", elapsedSec: 2700, failed: 2 },
  { id: "T-103", title: "Journal ordinal in fingerprint", lane: "ready", cost: null },
  {
    id: "T-104",
    title: "Which sandbox profile?",
    lane: "hold",
    cost: 0.31,
    health: "blocked",
    elapsedSec: 1500,
    attention: [{ kind: "question", at: T0 - 900 }],
  },
  { id: "T-105", title: "Lease generation check", lane: "run", slot: "slot-3", cost: 0.2, budgetUsd: 2, health: "stuck", elapsedSec: 4000, failed: 3 },
  { id: "T-106", title: "Quota-aware retry order", lane: "run", slot: "slot-5", cost: 0.6, wait: { wakeAt: T0 + 3000, plan: "claude-max" } },
  { id: "T-099", title: "Budget reserve/settle", lane: "done", cost: 2.76 },
];

export const slots: FloorSlot[] = [
  {
    id: "s1",
    name: "slot-1",
    lane: "claude",
    state: "running",
    ticket: { id: "T-101", title: "Add retry cap to outbox" },
    doing: "gate · attempt 2",
    since: T0 - 130,
  },
  {
    id: "s2",
    name: "slot-2",
    lane: "claude",
    state: "running",
    ticket: { id: "T-102", title: "Fix gate summary parser" },
    doing: "implement",
    since: T0 - 45,
    problems: 1,
  },
  {
    id: "s3",
    name: "slot-3",
    lane: "codex",
    state: "stuck",
    ticket: { id: "T-105", title: "Lease generation check" },
    doing: "pytest",
    since: T0 - 250,
    problems: 1,
  },
  { id: "s4", name: "slot-4", lane: "codex", state: "held", ticket: { id: "T-104", title: "Which sandbox profile?" }, idleWhy: "waits on your answer" },
  {
    id: "s5",
    name: "slot-5",
    lane: "claude",
    state: "waiting",
    ticket: { id: "T-106", title: "Quota-aware retry order" },
    wait: { wakeAt: T0 + 3000, plan: "claude-max" },
    since: T0 - 900,
  },
  { id: "s6", name: "slot-6", lane: "codex", state: "free", idleWhy: "no ready work" },
];
export const queue = [{ id: "T-103", title: "Journal ordinal in fingerprint" }];

export const lanes: CapacityLane[] = [
  {
    id: "claude",
    name: "claude-max",
    plan: "Max",
    model: "sonnet-5.5",
    order: 1,
    role: "in-use",
    state: "ok",
    windowPct: null,
    usageKnown: false,
    launches: 12,
    tokens: 182_000,
    slots: ["slot-1", "slot-2", "slot-5"],
    running: ["T-101", "T-102"],
    waiting: ["T-106"],
    statusAt: T0 - 90,
  },
  {
    id: "codex",
    name: "chatgpt",
    plan: "Pro",
    model: "gpt-5",
    order: 2,
    role: "next",
    state: "watch",
    windowPct: 61,
    forecastPct: 78,
    windowLabel: "5-hour",
    resetsAt: T0 + 3600,
    weekPct: 28,
    usageKnown: true,
    slots: ["slot-3", "slot-4"],
    running: ["T-105"],
    waiting: ["T-104"],
    statusAt: T0 - 120,
  },
  {
    id: "work",
    name: "work login",
    plan: "Team",
    order: 3,
    role: "exhausted",
    exhaustedUntil: T0 + 7200,
    state: "locked",
    windowPct: 100,
    lockedUntil: T0 + 7200,
    weekPct: 41,
    slots: [],
    running: [],
    waiting: [],
    statusAt: T0 - 300,
  },
];

export const waitingRuns = [{ wakeAt: T0 + 3000, plan: "claude-max" }];

/** Stage ids are the journal's node ids so the stepper can filter the demo list; "proof" has no lines of its own. */
export const stagesDemo: Stage[] = [
  { id: "proof", label: "Proof", state: "done", attempts: 1, ms: 41_000, cost: 0.09, proof: { before: true, after: true } },
  { id: "implement", label: "Fix", state: "done", attempts: 2, ms: 193_000, cost: 0.31 },
  { id: "gate", label: "Check", state: "running", attempts: 2, ms: 60_000, note: "re-running tests after arch check failed" },
  { id: "publish", label: "Publish", state: "pending", attempts: 0 },
];
export const places: Record<string, RunPlace> = {
  "T-101": { where: "sandbox", source: "yose.toml", ok: true },
  "T-102": { where: "direct", source: "default", ok: true },
};

export const needRuns: RunNeed[] = [
  { id: "T-105", title: "Lease generation check", health: "stuck", silentSince: T0 - 250 },
  { id: "T-102", title: "Fix gate summary parser", health: "working", silentSince: T0 - 5, failedGate: "arch skipped", gateAt: T0 - 600 },
];
