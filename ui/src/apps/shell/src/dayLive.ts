import type { Day } from "@yose/briefing";
import type { CapacityLane, RunCard, RunLine, Warning } from "@yose/contract";
import type { Snapshot } from "./live";

const GENERIC = { name: "run", version: 1, isDefault: true, stages: [{ id: "work", label: "Work" }] };

/** The briefing's view of what the server sends today. Fields the server cannot fill yet stay null; `runLines` and `warnings` are used as they arrive. */
export function dayFromSnapshot(d: Snapshot & { runLines?: RunLine[]; warnings?: Warning[] }, now: number): Day {
  const line = (c: RunCard): RunLine => ({
    id: c.id,
    ticket: { id: c.id, title: c.title },
    slot: c.slot,
    mode: "pool",
    workflow: GENERIC,
    position: { stop: c.lane === "hold" ? "answer" : "stage", stage: "work", attempt: 1, since: now - (c.elapsedSec ?? 0) },
    startedAt: c.elapsedSec ? now - c.elapsedSec : undefined,
    activeSec: c.elapsedSec ?? null,
    freshTokens: null,
    costUsd: c.cost,
  });
  const runs = d.runLines ?? d.cards.filter((c) => c.lane !== "done" && c.lane !== "ready").map(line);
  const icon = (l: CapacityLane) => (l.state === "locked" ? "🔴" : l.state === "watch" ? "🟠" : "🟢");
  const items = d.landing?.items ?? [];
  const costSum = d.costs.reduce((a, r) => a + (r.spent ?? 0), 0);
  return {
    now,
    runs,
    warnings: d.warnings ?? [],
    lastSeen: now - 8 * 3600,
    queue: d.queue.map((q) => ({ id: q.id, title: q.title, waitsOn: "a slot" })),
    landed: items.filter((i) => i.state === "landed").map((i) => ({ pr: i.pr, id: i.ticket ?? String(i.pr), at: i.since })),
    sentBack: items.filter((i) => i.state === "sent_back").map((i) => ({ pr: i.pr, id: i.ticket ?? String(i.pr), reason: i.detail ?? "sent back" })),
    slots: d.slots.map((s) => ({ id: s.id, name: s.name, mode: "pool" as const, idleWhy: s.idleWhy })),
    plans: d.lanes.map((l) => ({ id: l.id, name: l.name, icon: icon(l), pct: l.windowPct, weekPct: l.weekPct ?? null, resetsAt: l.resetsAt })),
    today: {
      costUsd: d.costs.some((r) => r.spent !== null) ? costSum : null,
      freshTokens: runs.some((r) => r.freshTokens !== null) ? runs.reduce((a, r) => a + (r.freshTokens ?? 0), 0) : null,
    },
  };
}
