/**
 * Wire contract between the Python runner and the UI. PROPOSAL, derived from the runner as of PR 40
 * (claude/runtime-defects): RunResult(state, ran, outputs, failed_node), journal Entry(run, fingerprint(stage, version, input), value, at),
 * the slot lease name and budget_usd. The runner emits no events yet; `project()` builds them from journal entries so the
 * UI stays a projection of the journal, never a second source of truth.
 */
export type RunState = "running" | "done" | "failed" | "stuck" | "hold";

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
}

/** The runner's journal Entry as any-pipeline stores it: stage is the node id (SLOT_NODE for the lease), at is a unix time. */
export interface JournalEntry { run: string; fingerprint: { stage: string; version: string; input: string }; value: string; at: number }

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
    if (node === SLOT_NODE) { out.push({ type: "system", text: `leased ${e.value}`, ts: e.at }); continue; }
    const attempt = (seen.get(node) ?? 0) + 1;
    seen.set(node, attempt);
    try {
      const v = JSON.parse(e.value) as { ok: boolean; output: string };
      out.push({ type: "tool", text: `${node} (attempt ${attempt})`, ts: e.at, node, attempt });
      for (const line of String(v.output).split("\n")) out.push({ type: v.ok ? "result" : "error", text: line, ts: e.at, node, attempt });
    } catch { out.push({ type: "system", text: `${node}: ${e.value}`, ts: e.at }); }
  }
  return out;
}

/** One durable owner question (block 10). Answering emits an intent back to the runner; the UI never resolves it alone. */
export interface HoldQuestion { id: string; run: string; prompt: string; options: string[]; answer?: string }

/** Spend of one run against its ceiling. spent is null when usage is unknown: shown as unknown, never as 0. */
export interface CostRow { run: string; spent: number | null; budgetUsd?: number }

export function totalSpent(rows: CostRow[]): { known: number; unknown: number } {
  let known = 0;
  let unknown = 0;
  for (const r of rows) { if (r.spent === null) unknown++; else known += r.spent; }
  return { known, unknown };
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
  running?: { text: string; startedAt: number };
  turns: { last: number | null; median: number | null }; // seconds the model took to answer
  tokens: { input: number | null; output: number | null; cacheRead: number | null; cacheCreate: number | null };
  commands: { total: number; failed: number };
  costUsd: number | null; // this run
  sessionCostUsd?: number | null; // everything in the session so far
  compactions: number;
  context: { used: number | null; max: number | null };
  quota?: { label: string; remaining: number | null; total: number | null; resetsAt?: number };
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
  const silent = now - s.lastEventAt;
  if (silent >= (opts.stuckAfter ?? 120) * patience) return "stuck";
  if (silent >= (opts.quietAfter ?? 30) * patience) return "quiet";
  return "working";
}
