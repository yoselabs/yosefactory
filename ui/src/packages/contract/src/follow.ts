import type { RunStatus, TranscriptEvent } from "./index";

/**
 * One line of the runner's event file (`.yose/events/<run>.jsonl`, written by yosefactory PR 44; the line format is documented
 * at the top of `events.py`). `at` is epoch seconds. Fields a given run does not report are absent or null: they are shown as unknown.
 */
export interface EventLine {
  at: number;
  type: "start" | "end" | "node" | "tool" | "assistant" | "tokens" | "error" | "system" | string;
  node?: string;
  attempt?: number;
  // start / end
  model?: string;
  status?: string;
  cost_usd?: number | null;
  // node
  state?: "start" | "end";
  ok?: boolean;
  // tool
  id?: string | null;
  text?: string;
  done?: boolean;
  exit?: number | null;
  ms?: number | null;
  out?: string;
  // tokens
  input?: number | null;
  cached?: number | null;
  output?: number | null;
  cache_write?: number | null;
  context?: number | null;
  window?: number | null;
  compactions?: number | null;
  final?: boolean;
}

const MAX_OUT_LINES = 400;

/** A status with nothing known yet: every figure the file has not reported stays null, never 0. */
export function emptyStatus(startedAt: number): RunStatus {
  return {
    harness: "claude-code",
    model: "?",
    startedAt,
    lastEventAt: startedAt,
    turns: { last: null, median: null },
    tokens: { input: null, output: null, cacheRead: null, cacheCreate: null },
    commands: { total: 0, failed: 0, failures: [] },
    costUsd: null,
    compactions: null,
    context: { used: null, max: null },
  };
}

const add = (a: number | null, b: number | null | undefined): number | null => (b === null || b === undefined ? a : (a ?? 0) + b);

/**
 * Follows a run by folding its event lines, one at a time, into transcript events and a status. State is kept in the object so the
 * caller can feed lines as the file grows. Cost is the sum of finished agent attempts (a running attempt's cost is not known until it ends).
 */
export class RunFollow {
  status: RunStatus;
  private counted = new Set<string>();
  private lastCall: { id: string; text: string } | null = null; // the call a following tokens line belongs to

  constructor(startedAt = Date.now() / 1000) {
    this.status = emptyStatus(startedAt);
  }

  /** Returns the transcript events this line adds. `status` is updated in place (a new object each time). */
  push(l: EventLine): TranscriptEvent[] {
    let s: RunStatus = { ...this.status, lastEventAt: l.at };
    const out: TranscriptEvent[] = [];
    const at = l.at;
    if (this.firstLine) {
      s = { ...s, startedAt: l.at };
      this.firstLine = false;
    }
    switch (l.type) {
      case "start":
        if (l.model) s.model = l.model;
        break;
      case "end":
        s = { ...s, running: undefined };
        if (l.cost_usd !== null && l.cost_usd !== undefined) s.costUsd = (s.costUsd ?? 0) + l.cost_usd;
        if (l.status && l.status !== "done") out.push({ type: "error", text: `agent run ${l.status}`, ts: at, node: l.node, attempt: l.attempt });
        break;
      case "node":
        if (l.state === "start") out.push({ type: "tool", text: `${l.node} (attempt ${l.attempt})`, ts: at, node: l.node, attempt: l.attempt, kind: "run" });
        else if (l.ok === false) out.push({ type: "error", text: `${l.node} failed (attempt ${l.attempt})`, ts: at, node: l.node, attempt: l.attempt });
        break;
      case "tool": {
        const text = l.text ?? "";
        const id = l.id ?? undefined;
        const key = id ?? `${l.node}:${l.attempt}:${text}`;
        if (!l.done) {
          this.counted.add(key);
          s.commands = { ...s.commands, total: s.commands.total + 1 };
          s.running = { text, startedAt: at };
          out.push({ type: "tool", text, id, ts: at, node: l.node, attempt: l.attempt });
          this.lastCall = id ? { id, text } : null;
        } else {
          if (!this.counted.has(key)) {
            s.commands = { ...s.commands, total: s.commands.total + 1 };
            this.counted.add(key);
          }
          const ok = l.ok !== false;
          const ms = l.ms ?? undefined;
          if (s.running?.text === text) s.running = undefined;
          if (!ok) {
            const f = { text, at, exit: l.exit ?? undefined };
            s.commands = { ...s.commands, failed: s.commands.failed + 1, failures: [...(s.commands.failures ?? []), f], recentFailed: undefined };
          }
          out.push({ type: "tool", text, id, ts: at, node: l.node, attempt: l.attempt, ok, ms, exit: l.exit ?? undefined });
          const lines = (l.out ?? "").split("\n").filter((x) => x !== "");
          for (const r of lines.slice(-MAX_OUT_LINES)) out.push({ type: "result", text: r, ts: at, parent: undefined });
        }
        break;
      }
      case "assistant":
        if (l.text) out.push({ type: "assistant", text: l.text, ts: at, node: l.node, attempt: l.attempt });
        break;
      case "tokens": {
        const cached = l.cached ?? null;
        const written = l.cache_write ?? null;
        const fresh = l.input === null || l.input === undefined ? null : Math.max(0, l.input - (cached ?? 0) - (written ?? 0));
        s.tokens = {
          input: add(s.tokens.input, fresh),
          output: add(s.tokens.output, l.output),
          cacheRead: add(s.tokens.cacheRead, cached),
          cacheCreate: add(s.tokens.cacheCreate, written),
        };
        if (l.context !== null && l.context !== undefined) s.context = { ...s.context, used: l.context };
        if (l.window !== null && l.window !== undefined) s.context = { ...s.context, max: l.window };
        if (l.compactions !== null && l.compactions !== undefined) s.compactions = l.compactions;
        // the request's tokens belong to the call it issued: the latest one started since the previous tokens line
        if (this.lastCall)
          out.push({
            type: "tool",
            text: this.lastCall.text,
            id: this.lastCall.id,
            ts: at,
            tok: { in: fresh === null && written === null ? null : (fresh ?? 0) + (written ?? 0), cached, out: l.output ?? null },
          });
        this.lastCall = null;
        break;
      }
      case "error":
        out.push({ type: "error", text: l.text ?? "error", ts: at });
        break;
      case "system":
        out.push({ type: "system", text: l.text ?? "", ts: at });
        break;
      default:
        break;
    }
    this.status = s;
    return out;
  }
  private firstLine = true;
}
