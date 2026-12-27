import type { Health, ToolKind } from "./index";
import type { QuotaWait } from "./waiting";
import { waitText } from "./waiting";

/** Facts the one-line summary is built from. All optional but health and now: a clause with no facts is left out. */
export interface SummaryInput {
  now: number;
  health: Health;
  attempt?: number;
  maxAttempts?: number;
  /** The node that failed in this or the previous attempt (a gate, a check). */
  failedNode?: string;
  failedCommands?: number;
  running?: { text: string; kind?: ToolKind; startedAt: number };
  hold?: string;
  silentFor?: number; // seconds
  done?: { sec: number; costUsd: number | null };
  stopped?: { stage: string; reason: string };
  wait?: QuotaWait;
  /** Leave the "now" clause out when a status sentence next to the line already says what is running. Default true. */
  withNow?: boolean;
}

const dur = (s: number): string =>
  s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.floor(s / 60)}m` : `${Math.floor(s / 3600)}h${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`;
const cut = (t: string, n: number): string => (t.length > n ? `${t.slice(0, n - 1)}…` : t);

/** "retry.py" from a tool call text: the last token's last path segment. */
function target(text: string): string {
  const parts = text.trim().split(/\s+/);
  const last = parts[parts.length - 1] ?? "";
  const name = last.split("/").filter(Boolean).pop() ?? last;
  return cut(name, 28);
}

function nowClause(i: SummaryInput): string {
  if (i.health === "done" && i.done) return `Landed in ${dur(i.done.sec)}${i.done.costUsd === null ? "" : ` · $${i.done.costUsd.toFixed(2)}`}`;
  if (i.stopped) return `Stopped at ${i.stopped.stage}: ${i.stopped.reason}`;
  if (i.wait) return waitText(i.wait, i.now);
  if (i.health === "blocked" && i.hold) return `Needs you: ${cut(i.hold, 60)}`;
  if (i.health === "stuck") return `silent for ${dur(i.silentFor ?? 0)}`;
  const r = i.running;
  if (r) {
    const again = (i.attempt ?? 1) > 1;
    switch (r.kind) {
      case "test":
        return again ? "re-running tests" : "running tests";
      case "edit":
        return `editing ${target(r.text)}`;
      case "read":
      case "search":
        return "reading code";
      case "git":
        return "committing";
      default:
        return `running ${cut(r.text.trim().split(/\s+/)[0] ?? "a command", 24)}`;
    }
  }
  return "thinking";
}

/**
 * One line above the tabs: attempt, last failure, now. Up to three clauses joined by " · "; a clause with no facts is dropped.
 * Sentence case, no emoji. Example: "Attempt 2 of 3 · gate failed · re-running tests".
 */
export function summary(i: SummaryInput): string {
  const clauses: string[] = [];
  if ((i.attempt ?? 1) > 1) clauses.push(`Attempt ${i.attempt}${i.maxAttempts ? ` of ${i.maxAttempts}` : ""}`);
  if (i.failedNode) clauses.push(`${i.failedNode} failed`);
  else if ((i.failedCommands ?? 0) >= 2) clauses.push(`${i.failedCommands} commands failed`);
  if (i.withNow !== false) {
    const n = nowClause(i);
    clauses.push(clauses.length === 0 ? n.charAt(0).toUpperCase() + n.slice(1) : n);
  }
  return clauses.join(" · ");
}

/** When the owner last looked at each ticket (unix seconds), kept in the browser so it can move server-side later. */
export interface SeenStore {
  get(id: string): number;
  mark(id: string, at: number): void;
}

export function seenStore(
  storage: Pick<Storage, "getItem" | "setItem"> | null = typeof localStorage === "undefined" ? null : localStorage,
  key = "yose-seen",
): SeenStore {
  const read = (): Record<string, number> => {
    try {
      return JSON.parse(storage?.getItem(key) ?? "{}") as Record<string, number>;
    } catch {
      return {};
    }
  };
  return {
    get: (id) => read()[id] ?? 0,
    mark(id, at) {
      try {
        storage?.setItem(key, JSON.stringify({ ...read(), [id]: at }));
      } catch {
        /* private mode: the dot just stays */
      }
    },
  };
}

/** Attention newer than the owner's last look: how many failures, how many questions. */
export function unseen(attention: { kind: "failure" | "question"; at: number }[] | undefined, seenAt: number): { failures: number; questions: number } {
  const fresh = (attention ?? []).filter((a) => a.at > seenAt);
  return { failures: fresh.filter((a) => a.kind === "failure").length, questions: fresh.filter((a) => a.kind === "question").length };
}
