/**
 * Wire contract between the Python runner and the UI. PROPOSAL, derived from the runner as of PR 40
 * (claude/runtime-defects): RunResult(state, ran, outputs, failed_node), journal Entry(run, fingerprint(stage, version, input), value, at),
 * the slot lease name and budget_usd. The runner emits no events yet; `project()` builds them from journal entries so the
 * UI stays a projection of the journal, never a second source of truth.
 */
import type { QuotaWait } from "./waiting";

/** One capacity window of this agent's license, e.g. the 5-hour and the weekly window each get an entry. */
export interface Quota {
  label: string;
  remaining: number | null;
  total: number | null;
  resetsAt?: number;
}

export type RunState = "running" | "done" | "failed" | "stuck" | "hold" | "waiting";

/** A ticket on the board: one run in one slot. cost is null when usage is unknown (never shown as 0). */
export interface RunCard {
  id: string; // run_id
  title: string;
  lane: Lane;
  slot?: string;
  cost: number | null;
  budgetUsd?: number;
  failedNode?: string;
  /** Swim-lane row id (a slot, a sandbox pool, a license). Cards without one share the default row. */
  swim?: string;
  /** Facts for the card's one-line health (dot, elapsed time, failed commands), so a stuck agent shows without opening it. */
  health?: Health;
  elapsedSec?: number;
  failed?: number;
  /** A run waiting for quota: calm, never a problem. */
  wait?: QuotaWait;
  /** Failures and questions with the time they appeared; the card shows a dot for any newer than the owner's last look. */
  attention?: { kind: "failure" | "question"; at: number }[];
}
export type Lane = "ready" | "run" | "gate" | "hold" | "done";

/** One line of the transcript. `tool` opens a group; the `result` lines after it belong to it. */
export type ToolKind = "read" | "edit" | "search" | "test" | "web" | "git" | "run";
export type GroupStatus = "running" | "done" | "failed";

/**
 * `kind` picks the emoji of a tool line; when absent the transcript infers it from the command.
 * `subagent` opens (or updates, same `id`) a collapsed nested group with its own status and cost; later events with
 * `parent` set to that id render inside it. Display only: nothing here starts a subagent.
 */
export interface TranscriptEvent {
  type: "user" | "assistant" | "tool" | "result" | "error" | "system" | "subagent";
  text: string;
  ts?: number;
  node?: string;
  attempt?: number;
  kind?: ToolKind;
  id?: string;
  parent?: string;
  status?: GroupStatus;
  cost?: number | null;
  /** On a `tool` event: how it ended and how long it took. Absent while it is still running. */
  ok?: boolean;
  ms?: number;
  /** On a finished `tool`: tokens the model spent on it, so a heavy call can explain itself. */
  tokens?: number;
  /** Tokens the model paid for the turn that issued this call: fresh input plus cache writes (in), cache reads (cached), output (out). Null = not reported. */
  tok?: { in: number | null; cached: number | null; out: number | null };
  exit?: number;
}

/** The runner's journal Entry as any-pipeline stores it: stage is the node id (SLOT_NODE for the lease), at is a unix time. */
export interface JournalEntry {
  run: string;
  fingerprint: { stage: string; version: string; input: string };
  value: string;
  at: number;
}

export const SLOT_NODE = "__slot__";

/**
 * Project journal entries of one run to transcript events. The attempt number lives inside the input digest, so it is
 * not recoverable from the entry: attempts are counted per stage in journal order. Unknown value shapes become `system`
 * lines, not errors. node value is JSON {ok, output}; the slot entry's value is the lease name.
 */
export function project(entries: JournalEntry[]): TranscriptEvent[] {
  const out: TranscriptEvent[] = [];
  const seen = new Map<string, number>();
  for (const e of [...entries].sort((a, b) => a.at - b.at)) {
    const node = e.fingerprint.stage;
    if (node === SLOT_NODE) {
      out.push({ type: "system", text: `leased ${e.value}`, ts: e.at });
      continue;
    }
    const attempt = (seen.get(node) ?? 0) + 1;
    seen.set(node, attempt);
    try {
      const v = JSON.parse(e.value) as { ok: boolean; output: string };
      out.push({ type: "tool", text: `${node} (attempt ${attempt})`, ts: e.at, node, attempt });
      for (const line of String(v.output).split("\n")) out.push({ type: v.ok ? "result" : "error", text: line, ts: e.at, node, attempt });
    } catch {
      out.push({ type: "system", text: `${node}: ${e.value}`, ts: e.at });
    }
  }
  return out;
}

/** One durable owner question (block 10). Answering emits an intent back to the runner; the UI never resolves it alone. */
export type NeedKind = "question" | "stuck" | "gate";
export interface HoldQuestion {
  id: string;
  run: string;
  prompt: string;
  options: string[];
  answer?: string;
  /** What needs the owner: a question from the agent (default), an agent that may be stuck, or a failed gate. */
  kind?: NeedKind;
  /** Unix seconds since it started waiting; the inbox shows how long. */
  since?: number;
}

export interface RunNeed {
  id: string;
  title: string;
  health: Health;
  silentSince: number;
  failedGate?: string;
  gateAt?: number;
}

/**
 * One list of everything that needs the owner, oldest wait first within each kind: stuck agents, failed gates, then
 * open questions. Derived from run health and gates plus the agent's own questions, so there is one place to look.
 * Answered questions drop out.
 */
export function needsYou(questions: HoldQuestion[], runs: RunNeed[], now: number): HoldQuestion[] {
  const out: HoldQuestion[] = [];
  for (const r of runs) {
    if (r.health === "stuck") {
      out.push({
        id: `stuck-${r.id}`,
        run: r.id,
        kind: "stuck",
        since: r.silentSince,
        options: ["Open", "Retry", "Stop"],
        prompt: `${r.title} may be stuck: no activity for ${Math.round(now - r.silentSince)} s.`,
      });
    }
    if (r.failedGate) {
      out.push({
        id: `gate-${r.id}`,
        run: r.id,
        kind: "gate",
        since: r.gateAt,
        options: ["Open", "Retry"],
        prompt: `${r.title}: gate failed (${r.failedGate}).`,
      });
    }
  }
  const order = { stuck: 0, gate: 1, question: 2 } as const;
  const qs = questions.filter((q) => q.answer === undefined).map((q) => ({ ...q, kind: q.kind ?? ("question" as const) }));
  return [...out, ...qs].sort((a, b) => order[a.kind!] - order[b.kind!] || (a.since ?? now) - (b.since ?? now));
}

/** Spend of one run against its ceiling. spent is null when usage is unknown: shown as unknown, never as 0. */
export interface CostRow {
  run: string;
  spent: number | null;
  budgetUsd?: number;
}

export function totalSpent(rows: CostRow[]): { known: number; unknown: number } {
  let known = 0;
  let unknown = 0;
  for (const r of rows) {
    if (r.spent === null) unknown++;
    else known += r.spent;
  }
  return { known, unknown };
}

export interface Problem {
  id: string;
  severity: "warn" | "bad";
  title: string;
  detail: string;
  items?: string[];
}

/**
 * Everything worth a human look, as plain sentences, worst first. The header shows only a count; the list opens on
 * click. One failed command among many is not a problem: it needs a rate above 15% or three failures.
 */
export function problems(s: RunStatus, now: number, h: Health): Problem[] {
  const out: Problem[] = [];
  const f = s.commands.failed;
  const rate = failureRate(s.commands);
  // Real sessions fail 2-3% of shell calls (Codex 3-23%), so a count or a low rate is not a problem. Flag a streak
  // (3 of the last 5), the same command failing twice, or a high rate over a meaningful number of commands.
  const byText = new Map<string, FailedCommand[]>();
  for (const c of s.commands.failures ?? []) byText.set(c.text, [...(byText.get(c.text) ?? []), c]);
  const repeated = [...byText.values()].some((v) => v.length >= 2);
  if (f > 0 && rate !== null && ((rate > 0.3 && s.commands.total >= 10) || (s.commands.recentFailed ?? 0) >= 3 || repeated)) {
    out.push({
      id: "failed-commands",
      severity: rate > 0.3 ? "bad" : "warn",
      title: `${f} of ${s.commands.total} commands failed`,
      detail:
        "A command that exits with an error. Some failures are normal while testing; a streak or the same command failing again means the agent is guessing.",
      items: [...byText.values()].map((v) => {
        const c = v[v.length - 1];
        if (!c) return "";
        return `${c.text}${v.length > 1 ? ` ×${v.length}` : ""}${c.exit !== undefined ? ` (exit ${c.exit})` : ""}${c.note ? ` · ${c.note}` : ""}`;
      }),
    });
  }
  if (h === "stuck") {
    out.push({
      id: "stuck",
      severity: "bad",
      title: "No activity for a long time",
      detail: `Nothing for ${Math.round(now - s.lastEventAt)} s${s.running ? ` while running ${s.running.text}` : ""}. It may be waiting on something that never finishes.`,
    });
  }
  const ctx = contextShare(s.context);
  if (ctx !== null && ctx > 0.9) {
    // the meter already shows fill; only the edge is worth a sentence
    out.push({
      id: "context",
      severity: "bad",
      title: `Context ${Math.round(ctx * 100)}% full`,
      detail: `${s.context.used} of ${s.context.max} tokens. Near the limit the harness compacts the conversation and the agent forgets detail.`,
    });
  }
  // Compactions are not a problem on their own: real long sessions compact about once per active hour.
  for (const q of s.quota ?? []) {
    if (q.remaining === null || !q.total) continue;
    const left = q.remaining / q.total;
    if (left < 0.25)
      out.push({
        id: `quota-${q.label}`,
        severity: left < 0.1 ? "bad" : "warn",
        title: `${q.label}: ${Math.round(left * 100)}% left`,
        detail: "Capacity left on the license this agent runs under.",
      });
  }
  if (s.budgetUsd !== undefined && s.costUsd !== null && s.costUsd >= s.budgetUsd * 0.8) {
    out.push({
      id: "budget",
      severity: s.costUsd >= s.budgetUsd ? "bad" : "warn",
      title: `Spent $${s.costUsd.toFixed(2)} of $${s.budgetUsd.toFixed(2)}`,
      detail: "Run budget.",
    });
  }
  return out.sort((a, b) => Number(b.severity === "bad") - Number(a.severity === "bad"));
}

/** What a ticket shows first: what we are doing and how far along. Comes from the task tracker (beads, Jira, ...). */
export interface Ticket {
  id: string;
  title: string;
  status: string; // the tracker's own word
  description: string;
  acceptance: { text: string; done: boolean }[];
  labels?: string[];
  blockedBy?: string[];
  links?: { title: string; url: string }[];
}

export function ticketProgress(t: Ticket): { done: number; total: number } {
  return { done: t.acceptance.filter((a) => a.done).length, total: t.acceptance.length };
}

export type SlotState = "starting" | "running" | "stuck" | "look" | "free" | "idle" | "held" | "waiting";

/** One row of the floor: a slot and what it holds. Modelled on the task-loop dashboard's slot card (settled by the owner). */
export interface FloorSlot {
  id: string;
  name: string;
  /** The license or lane this slot draws on. */
  lane: string;
  state: SlotState;
  ticket?: { id: string; title: string };
  /** What it is doing right now, e.g. "gate · attempt 2". */
  doing?: string;
  /** Unix seconds when the current state began. */
  since?: number;
  /** Why a free or idle slot is not working ("no ready work", "waits on your answer"). */
  idleWhy?: string;
  /** While starting: what setup is doing ("claimed · setup · rebase"). */
  startup?: string;
  problems?: number;
  /** While waiting for quota: when it wakes. Waiting is calm, not a problem. */
  wait?: import("./waiting").QuotaWait;
}

/**
 * One license/lane with its capacity windows. Percentages are USED, as the task-loop usage feed reports them.
 * `forecastPct` is where the window ends at this burn rate; `statusAt` is when the numbers were fetched.
 */
export interface CapacityLane {
  id: string;
  name: string;
  plan?: string;
  model?: string;
  state: "ok" | "watch" | "locked";
  windowPct: number | null;
  forecastPct?: number | null;
  windowLabel?: string; // "5-hour"
  resetsAt?: number;
  weekPct?: number | null;
  lockedUntil?: number;
  forecast?: string; // plain words, shown as written
  slots: string[];
  running: string[];
  waiting: string[];
  statusAt?: number;
  /** 1-based plan order (the order plans are tried). When any lane has it, lanes sort by it. */
  order?: number;
  role?: "in-use" | "next" | "standby" | "exhausted";
  exhaustedUntil?: number | null;
  launches?: number;
  tokens?: number | null;
  /** false: the usage feed has no percentages for this plan. */
  usageKnown?: boolean;
}

export const STALE_LANE_S = 3600;
/** Numbers older than an hour are not to be trusted: the card greys out and shows its age. */
export function laneStale(l: CapacityLane, now: number): boolean {
  return l.statusAt !== undefined && now - l.statusAt > STALE_LANE_S;
}
/** Worst first: locked, then running out, then fine; ties by highest use. */
export function lanesSorted(ls: CapacityLane[]): CapacityLane[] {
  if (ls.some((l) => l.order !== undefined)) return [...ls].sort((a, b) => (a.order ?? 1e9) - (b.order ?? 1e9));
  const rank = { locked: 0, watch: 1, ok: 2 } as const;
  return [...ls].sort((a, b) => rank[a.state] - rank[b.state] || (b.windowPct ?? 0) - (a.windowPct ?? 0));
}
/** The floor's counts line: how many slots running, stuck, waiting for the owner, free. */
export function floorCounts(slots: FloorSlot[]): { running: number; waiting: number; stuck: number; look: number; free: number } {
  const n = (...k: SlotState[]) => slots.filter((s) => k.includes(s.state)).length;
  return { running: n("starting", "running"), waiting: n("waiting"), stuck: n("stuck"), look: n("look"), free: n("free", "idle", "held") };
}

/** Lane from run state: failed/stuck go to hold (needs the owner), done to done. */
export function laneOf(state: RunState, hasGateNode = false): Lane {
  return state === "done" ? "done" : state === "failed" || state === "stuck" || state === "hold" ? "hold" : hasGateNode ? "gate" : "run";
}

/**
 * What the header of one running agent answers. All fields are facts the harness reports; health is derived.
 * `quota` is for THIS agent's license or model only, never an account-wide total. Unknown numbers are null, not 0.
 */
export interface RunStatus {
  harness: string; // "claude-code", "codex", ...
  model: string;
  license?: string; // which login or plan this run draws on
  startedAt: number; // unix seconds
  lastEventAt: number;
  /** The command in flight, if any. */
  /** `p95`: seconds a command of this kind usually takes at worst (from this agent's own history); widens the patience. */
  running?: { text: string; startedAt: number; p95?: number };
  /** Seconds the agent was actually working. Wall clock lies: the owner stepping away is not the agent stalling. */
  activeSec?: number;
  turns: { last: number | null; median: number | null }; // seconds the model took to answer
  tokens: { input: number | null; output: number | null; cacheRead: number | null; cacheCreate: number | null };
  /** `recentFailed`: failures among the last five commands, to catch a streak that the overall rate hides. */
  commands: { total: number; failed: number; recentFailed?: number; failures?: FailedCommand[] };
  budgetUsd?: number;
  costUsd: number | null; // this run
  sessionCostUsd?: number | null; // everything in the session so far
  compactions: number | null; // null: not reported
  context: { used: number | null; max: number | null };
  quota?: Quota[];
}

export interface FailedCommand {
  text: string;
  at: number;
  exit?: number;
  note?: string;
}

export type Health = "working" | "quiet" | "stuck" | "blocked" | "done";

/** cache_read / (cache_read + cache_create + input); null when nothing is known. */
export function cacheRatio(t: RunStatus["tokens"]): number | null {
  if (t.cacheRead === null) return null;
  const all = t.cacheRead + (t.cacheCreate ?? 0) + (t.input ?? 0);
  return all > 0 ? t.cacheRead / all : null;
}

export function failureRate(c: RunStatus["commands"]): number | null {
  return c.total > 0 ? c.failed / c.total : null;
}

export function contextShare(c: RunStatus["context"]): number | null {
  return c.used !== null && c.max ? c.used / c.max : null;
}

/**
 * Is it alive? Silence is judged against what is in flight: a running command earns more patience than a model that
 * should be answering. Defaults: quiet after 30 s, stuck after 120 s of silence, ×3 patience while a command runs.
 */
export function health(s: RunStatus, now: number, opts: { quietAfter?: number; stuckAfter?: number; done?: boolean; blocked?: boolean } = {}): Health {
  if (opts.done) return "done";
  if (opts.blocked) return "blocked";
  const patience = s.running ? 3 : 1;
  const typical = s.running?.p95 ?? 0; // real sessions: a 10-minute command is normal, not a stall
  const silent = now - s.lastEventAt;
  if (silent >= Math.max((opts.stuckAfter ?? 120) * patience, 2 * typical)) return "stuck";
  if (silent >= Math.max((opts.quietAfter ?? 30) * patience, typical)) return "quiet";
  return "working";
}

export * from "./briefing";
export * from "./controls";
export * from "./follow";
export * from "./summary";
export * from "./waiting";
