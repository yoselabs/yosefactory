import type { Day } from "@yose/briefing";
import { runLine } from "@yose/briefing";
import { type RunLine, type Warning, warningIcon } from "@yose/contract";
import { type Axis, axisTicks, hhmm, laneBar, nowLine, pct, resetTick } from "./lane";

export interface TimelineOptions {
  onOpen(runId: string, focus?: { warning?: string; stage?: string; attempt?: number }): void;
  onPlan?(planId: string | null): void;
  /** Unix seconds; defaults to the day's time moved forward by the wall clock since the last update. */
  now?: () => number;
}
export interface Timeline {
  update(day: Day): void;
  tick(): void;
}

export const PRESETS = { "1h": 3600, "2h": 2 * 3600, "3h": 3 * 3600, "12h": 12 * 3600 } as const;
export type Preset = keyof typeof PRESETS;
/** Where "now" sits on the axis, as a share of the width. */
export const NOW_AT = 0.8;

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function btn(cls: string, text: string, on: () => void): HTMLButtonElement {
  const b = el("button", cls, text);
  b.type = "button";
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    on();
  });
  return b;
}

const LIVE = new Set(["setup", "stage", "answer", "quota", "look"]);
const planMatches = (run: RunLine, plan: { name: string }): boolean => !!run.plan && run.plan.toLowerCase().includes(plan.name.toLowerCase());

export function timeline(root: HTMLElement, opts: TimelineOptions): Timeline {
  let day: Day | undefined;
  let stamp = Date.now();
  let preset: Preset = "2h";
  let only = false;
  let unit: "tokens" | "usd" = "tokens";
  let planFilter: string | null = null;

  const now = (): number => (opts.now ? opts.now() : day ? day.now + (Date.now() - stamp) / 1000 : Date.now() / 1000);
  const openWarnings = (d: Day, id: string): Warning[] => d.warnings.filter((w) => w.run === id && !w.dismissed);
  const isStuck = (d: Day, r: RunLine): boolean =>
    openWarnings(d, r.id).some((w) => w.kind === "stuck") || (r.waits ?? []).some((w) => w.kind === "silent" && w.to === undefined);

  function render(): void {
    root.replaceChildren();
    root.classList.add("yt");
    if (!day) return;
    const d = day;
    const n = now();
    const span = PRESETS[preset];
    const axis = { from: n - NOW_AT * span, to: n + (1 - NOW_AT) * span, now: n };
    const plan = d.plans.find((p) => p.id === planFilter);
    const wakeOf = (r: RunLine): number | undefined => d.plans.find((p) => planMatches(r, p))?.resetsAt;

    // Which runs are on screen.
    const keep = (r: RunLine): boolean => {
      if (plan && !planMatches(r, plan)) return false;
      if (only && !(openWarnings(d, r.id).length > 0 || r.position.stop === "answer")) return false;
      return true;
    };
    const slotKey = (r: RunLine): string | undefined => r.slot;
    const runBySlot = new Map<string, RunLine>();
    for (const r of d.runs) if (slotKey(r) && LIVE.has(r.position.stop)) runBySlot.set(slotKey(r)!, r);
    const poolSlots = d.slots.filter((s) => s.mode === "pool");
    const known = new Set(d.slots.flatMap((s) => [s.id, s.name]));
    const poolRuns = [
      ...poolSlots.map((s) => ({ slot: s, run: runBySlot.get(s.id) ?? runBySlot.get(s.name) })),
      ...d.runs.filter((r) => r.mode !== "fresh" && LIVE.has(r.position.stop) && !(r.slot && known.has(r.slot))).map((r) => ({ slot: undefined, run: r })),
    ];
    const freshRuns = d.runs.filter((r) => r.mode === "fresh" && LIVE.has(r.position.stop));

    // Header: counts, plan chips, controls.
    const live = d.runs.filter((r) => LIVE.has(r.position.stop));
    const stuck = live.filter((r) => isStuck(d, r)).length;
    const asking = live.filter((r) => r.position.stop === "answer").length;
    const free = poolSlots.filter((s) => !runBySlot.has(s.id) && !runBySlot.has(s.name)).length;
    const counts = el("div", "yt-counts");
    const parts: [string, string?][] = [
      [`${live.length} running`],
      ...(stuck ? [[`${stuck} 🧊`, "bad"] as [string, string]] : []),
      ...(asking ? [[`${asking} ❓`, "you"] as [string, string]] : []),
      ...(free ? [[`${free} free`] as [string]] : []),
    ];
    parts.forEach(([t, tone]) => {
      const s = el("span", undefined, t);
      if (tone) s.dataset.tone = tone;
      counts.append(s);
    });

    const controls = el("div", "yt-controls");
    for (const k of Object.keys(PRESETS) as Preset[]) {
      const b = btn("yt-preset", k, () => {
        preset = k;
        render();
      });
      b.dataset.preset = k;
      b.setAttribute("aria-pressed", String(k === preset));
      controls.append(b);
    }
    const onlyB = btn("yt-only", "only off", () => {
      only = !only;
      render();
    });
    onlyB.setAttribute("aria-pressed", String(only));
    const unitB = btn("yt-unit", unit === "tokens" ? "🪙" : "$", () => {
      unit = unit === "tokens" ? "usd" : "tokens";
      render();
    });
    unitB.title = "🪙 tokens | $";
    controls.append(onlyB, unitB);

    const plans = el("div", "yt-plans");
    for (const p of d.plans) {
      const chip = btn("yt-plan", `${p.icon} ${p.name} ${p.pct === null ? "?" : `${p.pct}%`}${p.resetsAt ? ` ↻${hhmm(p.resetsAt)}` : ""}`, () => {
        planFilter = planFilter === p.id ? null : p.id;
        opts.onPlan?.(planFilter);
        render();
      });
      chip.dataset.plan = p.id;
      chip.setAttribute("aria-pressed", String(planFilter === p.id));
      plans.append(chip);
    }
    const head = el("div", "yt-head");
    head.append(counts, controls);

    // Axis header.
    const axisRow = row(el("div", "yt-axis-label"), axisHeader(d, axis));
    axisRow.classList.add("yt-axisrow");

    root.append(head, plans, axisRow);

    // Rows.
    const group = (title: string, items: HTMLElement[]): void => {
      const g = el("section", "yt-group");
      g.append(el("h3", "yt-gh", title), ...items);
      root.append(g);
    };
    const poolItems = poolRuns
      .filter((x) => (x.run ? keep(x.run) : !only && !plan))
      .map((x) => (x.run ? runRow(d, x.run, axis, wakeOf(x.run)) : freeRow(x.slot!, axis)));
    const freshItems = freshRuns.filter(keep).map((r) => runRow(d, r, axis, wakeOf(r)));
    const startup = median(freshRuns.flatMap((r) => (r.waits ?? []).filter((w) => w.kind === "setup" && w.to !== undefined).map((w) => w.to! - w.from)));
    group(`♨️ Slot pool · ${poolSlots.length} slots`, poolItems);
    group(`📦 Fresh sandboxes · ${freshRuns.length} live${startup ? ` · start ~${Math.max(1, Math.round(startup / 60))}m` : ""}`, freshItems);

    // Queue.
    const q = el("div", "yt-queue");
    q.append(el("span", "yt-qh", "⏳ QUEUE"));
    for (const it of d.queue) {
      const c = el("span", "yt-q", `${it.id} (${it.waitsOn})${it.preflight ? " 🛫" : ""}`);
      c.dataset.id = it.id;
      c.title = it.title;
      q.append(c);
    }
    if (!d.queue.length) q.append(el("span", "yt-mut", "empty"));
    root.append(q);

    // Landing: landed ids as ticks on the same axis.
    const lane = laneWrap(axis, undefined);
    for (const l of d.landed) {
      const p = pct(l.at, axis);
      if (p < 0 || p > 100) continue;
      const t = el("span", "yt-landed", `✅${l.id}`);
      t.style.left = `${Math.round(p * 1000) / 1000}%`;
      t.dataset.id = l.id;
      t.title = `PR ${l.pr} · ${hhmm(l.at)}`;
      lane.append(t);
    }
    const landing = row(el("div", "yt-landing-label", "🚦 LANDING"), lane);
    landing.classList.add("yt-landing");
    root.append(landing);
    function laneWrap(a: Axis, run: RunLine | undefined): HTMLElement {
      const w = el("div", "yt-lane");
      if (run) w.append(laneBar(run, { ...a, wakeAt: wakeOf(run) }));
      for (const p of d.plans) {
        const t = p.resetsAt ? resetTick(p.resetsAt, a) : null;
        if (t) w.append(t);
      }
      w.append(nowLine(a));
      return w;
    }
    function runRow(dd: Day, r: RunLine, a: Axis, _wake?: number): HTMLElement {
      const left = el("div", "yt-left");
      const line = runLine(r, { now: a.now, unit, stuck: isStuck(dd, r), showSlot: true, warnings: openWarnings(dd, r.id) });
      left.append(line);
      const ws = openWarnings(dd, r.id);
      if (ws.length) {
        const wc = el("span", "yt-warns");
        for (const w of ws) {
          const b = btn("yt-warn", warningIcon(w.kind), () => opts.onOpen(r.id, { warning: w.id }));
          b.dataset.warning = w.id;
          b.title = w.text;
          wc.append(b);
        }
        left.append(wc);
      }
      const x = row(left, laneWrap(a, r));
      x.dataset.run = r.id;
      x.classList.add("yt-run");
      if (ws.length) x.dataset.warn = ws.some((w) => w.severity === "bad") ? "bad" : "warn";
      x.tabIndex = -1;
      x.addEventListener("click", (e) => {
        const seg = (e.target as HTMLElement).closest<HTMLElement>(".yt-seg");
        if (seg) opts.onOpen(r.id, { stage: seg.dataset.stage, attempt: Number(seg.dataset.attempt) });
        else opts.onOpen(r.id);
      });
      x.addEventListener("keydown", (e) => {
        if (e.key === "Enter") opts.onOpen(r.id);
      });
      return x;
    }
    function freeRow(s: Day["slots"][number], a: Axis): HTMLElement {
      const left = el("div", "yt-left yt-free");
      left.append(el("span", "yt-slotname", s.name), el("span", "yt-freeword", "free"));
      if (s.idleWhy) left.append(el("span", "yt-idle", s.idleWhy));
      const x = row(left, laneWrap(a, undefined));
      x.classList.add("yt-freerow");
      x.dataset.slot = s.id;
      return x;
    }
  }

  function axisHeader(d: Day, a: Axis): HTMLElement {
    const w = el("div", "yt-lane yt-axis");
    for (const t of axisTicks(a.from, a.to)) {
      const e = el("span", "yt-tick", t.label);
      e.style.left = `${Math.round(pct(t.t, a) * 1000) / 1000}%`;
      w.append(e);
    }
    for (const p of d.plans) {
      if (!p.resetsAt) continue;
      const p100 = pct(p.resetsAt, a);
      if (p100 < 0 || p100 > 100) continue;
      const e = el("span", "yt-resetlabel", `↻${hhmm(p.resetsAt)}`);
      e.style.left = `${Math.round(p100 * 1000) / 1000}%`;
      w.append(e);
    }
    w.append(nowLine(a));
    return w;
  }

  return {
    update(next) {
      day = next;
      stamp = Date.now();
      render();
    },
    tick() {
      render();
    },
  };
}

function row(left: HTMLElement, lane: HTMLElement): HTMLElement {
  const r = document.createElement("div");
  r.className = "yt-row";
  r.append(left, lane);
  return r;
}
function median(xs: number[]): number | null {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  return s[Math.floor(s.length / 2)] ?? null;
}
