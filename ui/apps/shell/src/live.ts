import type { Stage } from "@yose/stages";
import type { LandingState } from "@yose/landing";
import type { Trial } from "@yose/compare";
import type { QuotaWait, CapacityLane, CostRow, FloorSlot, HoldQuestion, RunCard, RunNeed, RunStatus, Ticket } from "@yose/contract";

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
  /** Newer server keys; absent on older servers. */
  stages?: Record<string, Stage[]>;
  waitingRuns?: (QuotaWait & { run: string })[];
  landing?: LandingState;
  cases?: { caseId: string; title: string; trials: Trial[] }[];
}

/** Ask the server we were served from for its state. Returns null when there is none (the hosted preview): the shell then shows sample data. */
export async function fetchSnapshot(): Promise<Snapshot | null> {
  try {
    const r = await fetch("api/state", { cache: "no-store" });
    if (!r.ok) return null;
    const j = (await r.json()) as Partial<Snapshot>;
    if (!Array.isArray(j.cards)) return null;
    return { cards: j.cards, slots: j.slots ?? [], queue: j.queue ?? [], lanes: j.lanes ?? [], questions: j.questions ?? [], needRuns: j.needRuns ?? [], costs: j.costs ?? [], tickets: j.tickets ?? {}, statuses: j.statuses ?? {}, stages: j.stages, waitingRuns: j.waitingRuns, landing: j.landing, cases: j.cases };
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
      if (Array.isArray(j.cards)) onState(j);
    } catch { /* a damaged event is skipped; the next one carries the whole state */ }
  });
  return () => es.close();
}

/** Send an intent. The server answers 202 pending; the change shows only when the runner confirms it in a later snapshot. */
export async function sendIntent(body: { run: string; kind: "answer" | "approve" | "stop" | "retry"; question?: string; value?: string }): Promise<string> {
  try {
    const { token } = (await (await fetch("api/session")).json()) as { token: string };
    const r = await fetch("api/intents", { method: "POST", headers: { "Content-Type": "application/json", "X-Yose-Token": token }, body: JSON.stringify(body) });
    return r.ok ? "Sent. Waiting for the runner to confirm." : `The server refused it (${r.status}).`;
  } catch {
    return "The server is not answering.";
  }
}
