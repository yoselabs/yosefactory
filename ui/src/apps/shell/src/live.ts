import type { Trial } from "@yose/compare";
import type { CapacityLane, CostRow, FloorSlot, HoldQuestion, QuotaWait, RunCard, RunNeed, RunStatus, Ticket, Warning } from "@yose/contract";
import type { LandingState } from "@yose/landing";
import type { Stage } from "@yose/stages";

/** One read model from the local server (`GET /api/state`; yosefactory PR 51). Key names and shapes are the contract's. */
export interface Snapshot {
  cards: RunCard[];
  slots: FloorSlot[];
  queue: { id: string; title: string }[];
  lanes: CapacityLane[];
  questions: HoldQuestion[];
  needRuns: RunNeed[];
  costs: CostRow[];
  tickets: Record<string, Ticket>;
  statuses: Record<string, RunStatus>;
  runs?: Record<string, { health?: string }>;
  /** Newer server keys; absent on older servers. */
  stages?: Record<string, Stage[]>;
  waitingRuns?: (QuotaWait & { run: string })[];
  landing?: LandingState;
  /** What the briefing wants from the server (spec: ui-cubes/balanced-ui-design.md section 6); used when present. */
  runLines?: import("@yose/contract").RunLine[];
  warnings?: import("@yose/contract").Warning[];
  cases?: { caseId: string; title: string; trials: Trial[] }[];
}

/** Ask the server we were served from for its state. Returns null when there is none (the hosted preview): the shell then shows sample data. */
export async function fetchSnapshot(): Promise<Snapshot | null> {
  try {
    const r = await fetch("api/state", { cache: "no-store" });
    if (!r.ok) return null;
    const j = (await r.json()) as Partial<Snapshot>;
    if (!Array.isArray(j.cards)) return null;
    return {
      cards: j.cards,
      slots: j.slots ?? [],
      queue: j.queue ?? [],
      lanes: j.lanes ?? [],
      questions: j.questions ?? [],
      needRuns: j.needRuns ?? [],
      costs: j.costs ?? [],
      tickets: j.tickets ?? {},
      statuses: j.statuses ?? {},
      stages: j.stages,
      waitingRuns: j.waitingRuns,
      landing: j.landing,
      cases: j.cases,
      runs: j.runs,
      runLines: j.runLines,
      warnings: normalizeWarnings(j.warnings),
    };
  } catch {
    return null;
  }
}

/** Server-sent events: one `state` event with the whole snapshot per real change. Returns a function that closes the stream. */
export function subscribe(onState: (s: Snapshot) => void): () => void {
  const es = new EventSource("api/stream");
  es.addEventListener("state", (e) => {
    try {
      const j = JSON.parse((e as MessageEvent<string>).data) as Snapshot;
      if (Array.isArray(j.cards)) onState({ ...j, warnings: normalizeWarnings(j.warnings) });
    } catch {
      /* a damaged event is skipped; the next one carries the whole state */
    }
  });
  return () => es.close();
}

/** Send an intent. The server answers 202 pending; the change shows only when the runner confirms it in a later snapshot. */
export async function sendIntent(body: {
  run: string;
  kind: "answer" | "approve" | "stop" | "retry" | "dismiss_warning" | "confirm_warning";
  id?: string;
  action?: string;
  question?: string;
  value?: string;
}): Promise<string> {
  try {
    const { token } = (await (await fetch("api/session")).json()) as { token: string };
    const r = await fetch("api/intents", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Yose-Token": token },
      body: JSON.stringify(body),
    });
    return r.ok ? "Sent. Waiting for the runner to confirm." : `The server refused it (${r.status}).`;
  } catch {
    return "The server is not answering.";
  }
}

/** A warning as the warnings thread sends it (yosefactory PR 61), in the shape the briefing draws. Ours pass through unchanged. */
interface ServerWarning {
  id: string;
  code: string;
  level: "notice" | "warn";
  run: string;
  node?: string;
  at: number;
  title: string;
  detail?: string;
  observed?: number;
  expected?: number;
  unit?: string;
  dismissed?: { at: number; verdict: "expected" | "real" };
}
const UNIT: Record<string, "tokens" | "usd" | "sec" | "attempts" | "pct" | "count"> = {
  times: "count",
  usd: "usd",
  seconds: "sec",
  tokens: "tokens",
  attempts: "attempts",
  percent: "pct",
  commands: "count",
};
const KIND: Record<string, string> = {
  repeat: "retry_loop",
  fail_streak: "retry_loop",
  tries: "retry_loop",
  retry_blind: "preflight",
  tool_hung: "stuck",
  node_time: "stuck",
  dead_agent: "stuck",
  time_vs_usual: "slow",
  over_budget: "burn",
  near_budget: "burn",
  cost_blind: "burn",
  cost_vs_usual: "burn",
  tokens_vs_usual: "burn",
  context: "burn",
  compactions: "burn",
  quota: "quota",
  loop_bound: "preflight",
  missing_tool: "preflight",
  budget_low: "preflight",
  harness: "preflight",
};
function normalizeWarnings(ws: unknown): Warning[] | undefined {
  if (!Array.isArray(ws)) return undefined;
  return ws.map((w): Warning => {
    if (!("code" in w)) return w as Warning;
    const x = w as ServerWarning;
    return {
      id: x.id,
      kind: !x.run && x.code === "quota" ? "preflight" : (KIND[x.code] ?? x.code),
      severity: x.level === "warn" ? "bad" : "warn",
      scope: x.run ? "run" : "factory",
      run: x.run || undefined,
      stage: x.node,
      since: x.at,
      value: x.observed,
      usual: x.expected,
      unit: x.unit ? UNIT[x.unit] : undefined,
      text: x.title,
      score: x.level === "warn" ? 2 : 1,
      evidence: x.detail ? [{ label: x.detail, run: x.run || undefined, stage: x.node }] : [],
      actions: x.run && x.level === "warn" ? ["stop"] : [],
      dismissed: x.dismissed ? { at: x.dismissed.at, value: x.observed, verdict: x.dismissed.verdict } : undefined,
    };
  });
}
