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
