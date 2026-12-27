/**
 * The briefing model: where every ticket is, what looks off, and how to say it in one sentence. Plain data in, plain
 * data out, so the server can fill it and the views only draw it. Spec: ui-cubes/balanced-ui-design.md.
 * Unknown is `null`, never 0.
 */
export interface WorkflowRef {
  name: string;
  version: number;
  hash?: string;
  parent?: number;
  isDefault: boolean;
  stages: { id: string; label: string }[];
  experiment?: { id: string; name: string; arm: string };
}

export type Stop = "queue" | "setup" | "stage" | "answer" | "quota" | "look" | "landing" | "landed" | "failed" | "stopped";
export interface Position {
  stop: Stop;
  stage?: string;
  attempt: number;
  maxAttempts?: number;
  /** Unix seconds the current stop began. */
  since: number;
  waitsOn?: string;
  /** Times it went back to an earlier stage. */
  wentBack?: number;
  /** Stages that finished, in order (repeats allowed): the track's filled dots. */
  done?: string[];
  failed?: boolean;
}

export interface StageUse {
  stage: string;
  attempt: number;
  state: "running" | "ok" | "failed" | "skipped";
  from: number;
  to?: number;
  activeSec: number | null;
  freshTokens: number | null;
  costUsd: number | null;
}

export interface Wait {
  kind: "queue" | "setup" | "answer" | "quota" | "silent" | "look" | "landing";
  from: number;
  to?: number;
}

export interface Usual {
  p50: number;
  p90: number;
}
export interface Baseline {
  basis: "version" | "parent" | "cap" | "none";
  n: number;
  fromVersion?: number;
  run: { activeSec?: Usual; freshTokens?: Usual; costUsd?: Usual };
  stages: Record<string, { activeSec?: Usual; freshTokens?: Usual }>;
}

export interface RunLine {
  id: string;
  ticket: { id: string; title: string };
  slot?: string;
  mode?: "pool" | "fresh";
  plan?: string;
  model?: string;
  workflow: WorkflowRef;
  position: Position;
  startedAt?: number;
  activeSec: number | null;
  freshTokens: number | null;
  costUsd: number | null;
  cap?: { freshTokens?: number; usd?: number; activeSec?: number; attempts?: number };
  baseline?: Baseline;
  stagesUsed?: StageUse[];
  waits?: Wait[];
  expectedEndAt?: number;
  /** Ids of open warnings. */
  warnings?: string[];
}

export type WarningKind = "burn" | "slow" | "retry_loop" | "stuck" | "quota" | "same_failure" | "preflight" | (string & {});
export type WarningAction = "stop" | "park" | "retry" | "hold_queue" | "open_workflow";
export interface Evidence {
  label: string;
  run?: string;
  stage?: string;
  attempt?: number;
  eventId?: string;
  chip?: "time" | "tokens" | "failed" | "attempts" | "usual";
}
export interface Warning {
  id: string;
  kind: WarningKind;
  severity: "warn" | "bad";
  scope: "run" | "workflow" | "plan" | "slot" | "factory";
  run?: string;
  stage?: string;
  plan?: string;
  runs?: string[];
  since: number;
  value?: number;
  usual?: number;
  p90?: number;
  unit?: "tokens" | "usd" | "sec" | "attempts" | "pct" | "count";
  text: string;
  /** Waste at stake, for ranking. */
  score: number;
  evidence: Evidence[];
  /** The first is the confirm button. */
  actions: WarningAction[];
  dismissed?: { at: number; value?: number; verdict: "expected" | "real" };
}

export const WARNING_ICON: Record<string, string> = { burn: "🪙", slow: "🐢", retry_loop: "🔁", stuck: "🧊", quota: "🔋", same_failure: "♻️", preflight: "🛫" };
export const warningIcon = (k: WarningKind): string => WARNING_ICON[k] ?? "⚠";
export const ACTION_LABEL: Record<WarningAction, string> = {
  stop: "⏹ Stop",
  park: "⏸ Park",
  retry: "↻ Retry",
  hold_queue: "⏸ Hold",
  open_workflow: "✎ Workflow",
};

/** What the owner sees: open warnings only, one per run (its worst), ranked worst first, with how many were folded in. */
export function rankWarnings(ws: Warning[]): { w: Warning; more: number }[] {
  const open = ws.filter((w) => !w.dismissed);
  const byRun = new Map<string, Warning[]>();
  for (const w of open) byRun.set(w.run ?? w.id, [...(byRun.get(w.run ?? w.id) ?? []), w]);
  const sev = (w: Warning) => (w.severity === "bad" ? 0 : 1);
  const cmp = (a: Warning, b: Warning) =>
    sev(a) - sev(b) || (a.kind === "preflight" ? 1 : 0) - (b.kind === "preflight" ? 1 : 0) || b.score - a.score || a.since - b.since;
  return [...byRun.values()]
    .flatMap((v) => {
      const w = [...v].sort(cmp)[0];
      return w ? [{ w, more: v.length - 1 }] : [];
    })
    .sort((a, b) => cmp(a.w, b.w));
}

/** A dismissed warning comes back only when the value grew another 1.5x or it got worse. */
export function reopened(w: Warning, now: Warning): boolean {
  if (!w.dismissed) return false;
  if (w.severity === "warn" && now.severity === "bad") return true;
  return w.dismissed.value !== undefined && now.value !== undefined && now.value >= w.dismissed.value * 1.5;
}

/** Fresh tokens against the usual for the run: ratio to the median, or null when there is no baseline or no value. */
export function burnRatio(r: RunLine): number | null {
  const u = r.baseline?.run.freshTokens?.p50;
  if (r.freshTokens === null || !u) return null;
  return r.freshTokens / u;
}

/** The track: one dot per stage of the workflow, between fixed bookends. */
export type Dot = { id: string; mark: "done" | "now" | "todo" | "failed"; attempt: number; wait?: "answer" | "quota" | "stuck" };
export function trackDots(r: RunLine, stuck = false): Dot[] {
  const p = r.position;
  const done = new Map<string, number>();
  for (const s of p.done ?? []) done.set(s, (done.get(s) ?? 0) + 1);
  const ids = r.workflow.stages.map((s) => s.id);
  const nowIdx = p.stage ? ids.indexOf(p.stage) : -1;
  return ids.map((id, i) => {
    const wait = p.stop === "answer" ? "answer" : p.stop === "quota" ? "quota" : stuck ? "stuck" : undefined;
    if (p.stop === "failed" && i === nowIdx) return { id, mark: "failed" as const, attempt: p.attempt };
    if (i === nowIdx && ["stage", "answer", "quota"].includes(p.stop)) return { id, mark: "now" as const, attempt: p.attempt, wait };
    const reached = ["look", "landing", "landed"].includes(p.stop) || (nowIdx >= 0 && i < nowIdx) || done.has(id);
    return { id, mark: reached ? ("done" as const) : ("todo" as const), attempt: done.get(id) ?? 1 };
  });
}

export interface DayCounts {
  running: number;
  needs: number;
  off: number;
  waitingQuota: number;
  wakeAt?: number;
  queued: number;
  landed: number;
  sentBack: number;
  costUsd: number | null;
  freshTokens: number | null;
}
export const fmtFresh = (n: number | null): string =>
  n === null ? "?" : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : `${n}`;
export const fmtUsd = (n: number | null): string => (n === null ? "$?" : `$${n.toFixed(2)}`);
export const fmtDur = (sec: number | null): string => {
  if (sec === null) return "?";
  const s = Math.round(sec);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return `${h}h ${String(m % 60).padStart(2, "0")}m`;
};

/** The one sentence, fixed order; a zero part is left out. */
export function sentence(c: DayCounts, sinceLabel?: string): string {
  const p: string[] = [];
  if (c.running) p.push(`${c.running} running`);
  if (c.needs) p.push(`${c.needs} need you`);
  if (c.off) p.push(`${c.off} look off`);
  if (c.waitingQuota) p.push(`${c.waitingQuota} 💤${c.wakeAt ? ` until ${new Date(c.wakeAt * 1000).toTimeString().slice(0, 5)}` : ""}`);
  if (c.queued) p.push(`${c.queued} ⏳`);
  if (c.landed || c.sentBack)
    p.push(`${sinceLabel ? `since ${sinceLabel}: ` : ""}${[c.landed ? `${c.landed} ✅` : "", c.sentBack ? `${c.sentBack} ↩` : ""].filter(Boolean).join(", ")}`);
  const spent = [c.costUsd !== null ? fmtUsd(c.costUsd) : "", c.freshTokens !== null ? fmtFresh(c.freshTokens) : ""].filter(Boolean).join(" · ");
  if (spent) p.push(spent);
  if (!c.needs && !c.off) p.push("all quiet");
  return p.join(" · ");
}
