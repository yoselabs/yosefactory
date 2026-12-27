import { fmtDur, type RunLine, type StageUse, type Wait } from "@yose/contract";

/** The visible window in unix seconds, and where "now" is. */
export interface Axis {
  from: number;
  to: number;
  now: number /** When the plan this run waits on wakes, for a quota wait. */;
  wakeAt?: number;
}

/** Where a time sits on the axis, in percent of its width (unclipped). */
export const pct = (t: number, a: Pick<Axis, "from" | "to">): number => ((t - a.from) / (a.to - a.from)) * 100;
const r3 = (n: number): number => Math.round(n * 1000) / 1000;

/** A span clipped to the window, or null when it is entirely outside. */
export function span(from: number, to: number, a: Pick<Axis, "from" | "to">): { left: number; width: number } | null {
  const l = pct(from, a),
    r = pct(to, a);
  if (r <= 0 || l >= 100 || r <= l) return null;
  const cl = Math.max(0, l),
    cr = Math.min(100, r);
  return { left: r3(cl), width: r3(cr - cl) };
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function place(e: HTMLElement, s: { left: number; width: number }): HTMLElement {
  e.style.left = `${s.left}%`;
  e.style.width = `${s.width}%`;
  return e;
}

const SUP: Record<string, string> = { "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹" };
export const attemptMark = (n: number): string => (n <= 1 ? "" : (SUP[String(n)] ?? `·${n}`));

/** Waits that stop the work bar where they begin. */
const STOPPING: Wait["kind"][] = ["silent", "answer", "quota"];

/** Axis hour labels inside the window. Step: 15 min up to 1.5 h, hourly up to 6 h, then 2-hourly. */
export function axisTicks(from: number, to: number): { t: number; label: string }[] {
  const span = to - from;
  const step = span <= 5400 ? 900 : span <= 6 * 3600 ? 3600 : 7200;
  const out: { t: number; label: string }[] = [];
  const d = new Date(from * 1000);
  d.setSeconds(0, 0);
  d.setMinutes(step >= 3600 ? 0 : Math.floor(d.getMinutes() / 15) * 15);
  for (let t = Math.floor(d.getTime() / 1000); t <= to; t += step) {
    if (t < from) continue;
    out.push({ t, label: hhmm(t) });
  }
  return out;
}
export const hhmm = (t: number): string => new Date(t * 1000).toTimeString().slice(0, 5);

export function nowLine(a: Axis): HTMLElement {
  const n = el("div", "yt-now");
  n.style.left = `${r3(pct(a.now, a))}%`;
  return n;
}
export function resetTick(t: number, a: Pick<Axis, "from" | "to">): HTMLElement | null {
  const p = pct(t, a);
  if (p < 0 || p > 100) return null;
  const e = el("div", "yt-reset");
  e.style.left = `${r3(p)}%`;
  e.title = `↻${hhmm(t)}`;
  return e;
}

/** One run's bar on a time axis. Children are positioned in percent, clipped to the window. */
export function laneBar(run: RunLine, a: Axis): HTMLElement {
  const bar = el("div", "yt-bar");
  bar.dataset.run = run.id;
  const waits = run.waits ?? [];
  const stopAt = Math.min(a.now, ...waits.filter((w) => STOPPING.includes(w.kind) && w.to === undefined).map((w) => w.from));

  // Expectation outline: start to usual finish, tick at p90, overflow amber past p90 and red past 2x.
  const bl = run.baseline;
  if (bl && bl.basis !== "none" && run.startedAt !== undefined && run.expectedEndAt !== undefined) {
    const usual = run.expectedEndAt - run.startedAt;
    const o = span(run.startedAt, run.expectedEndAt, a);
    if (o) {
      const e = place(el("div", "yt-usual"), o);
      bar.append(e);
    }
    const p90 = bl.run.activeSec?.p90;
    if (p90 !== undefined) {
      const p90End = run.startedAt + p90;
      const tp = pct(p90End, a);
      if (tp >= 0 && tp <= 100) {
        const t = el("div", "yt-p90");
        t.style.left = `${r3(tp)}%`;
        bar.append(t);
      }
      const redAt = run.startedAt + 2 * usual;
      const amber = span(p90End, Math.min(a.now, redAt), a);
      if (amber && a.now > p90End) {
        const e = place(el("div", "yt-over"), amber);
        e.dataset.level = "warn";
        bar.append(e);
      }
      const red = span(redAt, a.now, a);
      if (red && a.now > redAt) {
        const e = place(el("div", "yt-over"), red);
        e.dataset.level = "bad";
        bar.append(e);
      }
    }
  }

  // Waits, drawn differently from work.
  for (const w of waits) {
    if (w.kind === "queue") continue;
    const end = w.kind === "quota" ? (w.to ?? a.wakeAt ?? a.now) : (w.to ?? a.now);
    const s = span(w.from, end, a);
    if (!s) continue;
    const e = place(el("div", "yt-wait"), s);
    e.dataset.kind = w.kind;
    if (w.kind === "answer") e.textContent = "❓";
    else if (w.kind === "setup" && run.mode === "fresh" && w.to !== undefined) e.textContent = fmtDur(w.to - w.from);
    bar.append(e);
  }

  // Work segments: one per stage use, a repeat gets a notch and its attempt number.
  const ids = run.workflow.stages.map((s) => s.id);
  for (const u of run.stagesUsed ?? []) {
    const end = u.state === "running" || u.to === undefined ? stopAt : u.to;
    const s = span(u.from, end, a);
    if (!s) continue;
    bar.append(segment(u, s, Math.max(0, ids.indexOf(u.stage))));
  }
  return bar;
}

function segment(u: StageUse, s: { left: number; width: number }, tint: number): HTMLElement {
  const e = place(el("div", "yt-seg", `${u.stage}${attemptMark(u.attempt)}`), s);
  e.dataset.stage = u.stage;
  e.dataset.attempt = String(u.attempt);
  e.dataset.state = u.state;
  e.dataset.tint = String(tint % 5);
  if (u.attempt > 1) e.classList.add("yt-notch");
  return e;
}
