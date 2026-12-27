import type { CapacityLane } from "./index";

/** A run waiting for quota. `wakeAt` is unix seconds, null when the plan gave no reset time. Waiting is not a problem. */
export interface QuotaWait {
  wakeAt: number | null;
  plan: string;
  node?: string /** When the next try happens if the reset is unknown (default now + 30 min). */;
  retryAt?: number;
}

const pad = (n: number) => String(n).padStart(2, "0");

/** Local HH:MM (24 h); with `now`, another day than `now` gets a short weekday in front ("Tue 09:00"). */
export function fmtClock(epochSec: number, now?: number): string {
  const d = new Date(epochSec * 1000);
  const t = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false });
  if (now !== undefined && new Date(now * 1000).toDateString() !== d.toDateString()) {
    return `${d.toLocaleDateString("en-US", { weekday: "short" })} ${t}`;
  }
  return t;
}

function span(sec: number): string {
  const m = Math.max(1, Math.floor(sec / 60));
  return m < 60 ? `${m}m` : `${Math.floor(m / 60)}h ${pad(m % 60)}m`;
}

export function waitText(w: QuotaWait, now: number): string {
  if (w.wakeAt === null) return `Waiting · retry at ${fmtClock(w.retryAt ?? now + 1800, now)} · ${w.plan} gave no reset time`;
  if (w.wakeAt < now) return `Wake time passed ${span(now - w.wakeAt)} ago · rerun to continue`;
  const left = w.wakeAt - now;
  return `Waiting until ${fmtClock(w.wakeAt, now)} · ${w.plan} resets${left < 3600 ? ` (in ${Math.max(1, Math.round(left / 60))}m)` : ""}`;
}

/** Calm unless the wake time has passed and nothing resumed the run. Never red. */
export function waitTone(w: QuotaWait, now: number): "calm" | "amber" {
  return w.wakeAt !== null && w.wakeAt < now ? "amber" : "calm";
}

/** One sentence on top of the capacity view: which plan is used now, which comes next. */
export function capacitySummary(lanes: CapacityLane[], now: number, waitingRuns: QuotaWait[] = []): string {
  void now;
  const ordered = [...lanes].sort((a, b) => (a.order ?? 1e9) - (b.order ?? 1e9));
  if (!ordered.length) return "No plans.";
  const used = ordered.filter((l) => l.role === "exhausted");
  const live = ordered.filter((l) => l.role !== "exhausted");
  if (!live.length) {
    const n = waitingRuns.length;
    const wakes = waitingRuns.filter((w) => w.wakeAt !== null).sort((a, b) => a.wakeAt! - b.wakeAt!);
    const first = wakes[0];
    return `All plans used up. ${n === 0 ? "No runs waiting." : `${n} run${n === 1 ? "" : "s"} waiting${first ? `; first wake ${fmtClock(first.wakeAt!, now)} (${first.plan})` : ""}.`}`;
  }
  const cur = live.find((l) => l.role === "in-use") ?? live[0];
  if (!cur) return "No plan is available.";
  if (used.length) {
    const u = used[0]!;
    return `Now: ${cur.name} (${u.name} used up${u.exhaustedUntil ? `, back at ${fmtClock(u.exhaustedUntil, now)}` : ""}).`;
  }
  const next = live.find((l) => l !== cur && l.role === "next") ?? live.find((l) => l !== cur);
  return next ? `Now: ${cur.name}. Next: ${next.name} when it runs out.` : `Now: ${cur.name}. No other plan.`;
}
