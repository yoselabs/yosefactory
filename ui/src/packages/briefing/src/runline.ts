import { burnRatio, fmtDur, fmtFresh, fmtUsd, type RunLine, type StageUse, trackDots, type Warning, warningIcon } from "@yose/contract";

export interface RunLineOptions {
  /** Unix seconds. */
  now: number;
  unit?: "tokens" | "usd";
  /** The run looks stuck (a 🧊 warning is open): drawn in place of the current dot. */
  stuck?: boolean;
  showSlot?: boolean;
  /** Open warnings of this run, for the hover card. */
  warnings?: Warning[];
  onOpen?: (runId: string) => void;
}

/** Class naming convention of the shared ticket line; the css lives in briefing.css. */
export const runLineCss = "yr";

const SUP = ["⁰", "¹", "²", "³", "⁴", "⁵", "⁶", "⁷", "⁸", "⁹"];
export const sup = (n: number): string =>
  String(n)
    .split("")
    .map((c) => SUP[+c] ?? c)
    .join("");

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

/** Keeps both ends of a long title: `put loses YAML com…ments`. Short titles are left alone. */
export function ellipsis(s: string, max = 28): string {
  if (s.length <= max) return s;
  const head = Math.ceil((max - 1) * 0.6);
  const tail = max - 1 - head;
  return `${s.slice(0, head)}…${s.slice(s.length - tail)}`;
}

const hhmm = (t: number): string => new Date(t * 1000).toTimeString().slice(0, 5);

export function stateEmoji(run: RunLine, stuck = false): string {
  const stop = run.position.stop;
  if (stop === "answer") return "❓";
  if (stop === "quota") return "💤";
  if (stuck) return "🧊";
  return { queue: "⏳", look: "👀", landing: "🚦", landed: "✅", failed: "✕", setup: "📦" }[stop as string] ?? "";
}

const REACHED: Record<string, number> = { queue: 0, setup: 0, stage: 1, answer: 1, quota: 1, failed: 1, stopped: 1, look: 2, landing: 3, landed: 4 };

/** `⏳ ●●◐○ 👀🚦✅` as one element. */
export function track(run: RunLine, stuck = false): HTMLElement {
  const t = el("span", "yr-track");
  t.setAttribute("role", "img");
  const at = REACHED[run.position.stop] ?? 1;
  const bookend = (ch: string, reached: boolean): HTMLElement => {
    const b = el("span", "yr-bk", ch);
    b.dataset.reached = reached ? "1" : "0";
    return b;
  };
  t.append(bookend("⏳", true));
  const dots = trackDots(run, stuck);
  for (const d of dots) {
    if (d.mark === "now" && run.position.wentBack) t.append(el("span", "yr-back", "↩"));
    let ch = d.mark === "done" ? "●" : d.mark === "now" ? "◐" : d.mark === "failed" ? "✕" : "○";
    if (d.mark === "now" && d.wait) ch = d.wait === "answer" ? "❓" : d.wait === "quota" ? "💤" : "🧊";
    const s = el("span", "yr-dot", ch + (d.attempt > 1 && d.mark !== "todo" ? sup(d.attempt) : ""));
    s.dataset.mark = d.mark;
    if (d.wait) s.dataset.wait = d.wait;
    s.title = run.workflow.stages.find((x) => x.id === d.id)?.label ?? d.id;
    t.append(s);
  }
  t.append(bookend("👀", at >= 2), bookend("🚦", at >= 3), bookend("✅", at >= 4));
  t.setAttribute("aria-label", `${run.ticket.id} at ${run.position.stage ?? run.position.stop}`);
  return t;
}

/** The 60 px bullet bar: fill = value scaled to 2x usual, tick at usual, second tick at p90. */
export function burnMeter(run: RunLine, unit: "tokens" | "usd" = "tokens"): HTMLElement {
  const m = el("span", "yr-burn");
  const value = unit === "usd" ? run.costUsd : run.freshTokens;
  const u = unit === "usd" ? run.baseline?.run.costUsd : run.baseline?.run.freshTokens;
  const fmt = (n: number | null) => (unit === "usd" ? fmtUsd(n) : fmtFresh(n));
  const ratio = unit === "usd" ? (value !== null && u?.p50 ? value / u.p50 : null) : burnRatio(run);
  if (value === null || !u?.p50 || ratio === null) {
    m.dataset.baseline = "none";
    m.append(el("span", "yr-num", `${fmt(value)} ~?`));
    m.title = value === null ? "unknown" : "no baseline yet";
    return m;
  }
  const bar = el("span", "yr-bar");
  const scale = u.p50 * 2;
  const fill = el("span", "yr-fill");
  fill.style.width = `${Math.round(Math.min(1, value / scale) * 100)}%`;
  const t1 = el("span", "yr-tick");
  t1.style.left = "50%";
  const t2 = el("span", "yr-tick yr-p90");
  t2.style.left = `${Math.round(Math.min(1, u.p90 / scale) * 100)}%`;
  bar.append(fill, t1, t2);
  m.append(bar, el("span", "yr-ratio", `${ratio.toFixed(1)}×`));
  if (ratio > 1.5) m.dataset.heat = ratio >= 2 ? "hot" : "warm";
  m.title = `${fmt(value)} against ~${fmt(u.p50)} (p90 ${fmt(u.p90)})`;
  return m;
}

export const versionTag = (run: RunLine): string => `${run.workflow.name}@v${run.workflow.version}`;

function stageLines(run: RunLine): string {
  const parts: string[] = [];
  const queued = (run.waits ?? []).filter((w) => w.kind === "queue" || w.kind === "setup").reduce((a, w) => a + ((w.to ?? run.position.since) - w.from), 0);
  parts.push(`⏳${queued > 0 ? ` ${fmtDur(queued)}` : ""}`);
  const by = new Map<string, StageUse[]>();
  for (const u of run.stagesUsed ?? []) by.set(u.stage, [...(by.get(u.stage) ?? []), u]);
  for (const s of run.workflow.stages) {
    const us = by.get(s.id) ?? [];
    const now = run.position.stage === s.id && ["stage", "answer", "quota"].includes(run.position.stop);
    if (!us.length && !now) {
      parts.push(`${s.id} ○`);
      continue;
    }
    const sec = us.reduce<number | null>((a, u) => (u.activeSec === null || a === null ? null : a + u.activeSec), 0);
    const tok = us.reduce<number | null>((a, u) => (u.freshTokens === null || a === null ? null : a + u.freshTokens), 0);
    const att = Math.max(1, ...us.map((u) => u.attempt));
    const mark = us.some((u) => u.state === "failed") && !now ? "✕" : now ? "◐" : "✓";
    const usual = run.baseline?.stages[s.id];
    const over: string[] = [];
    if (usual?.activeSec && sec !== null && sec > usual.activeSec.p50) over.push(`~${fmtDur(usual.activeSec.p50)}`);
    if (usual?.freshTokens && tok !== null && tok > usual.freshTokens.p50) over.push(`~${fmtFresh(usual.freshTokens.p50)}`);
    parts.push(`${s.id} ${mark}${att > 1 ? sup(att) : ""} ${fmtDur(sec)} ${fmtFresh(tok)}${over.length ? ` (${over.join(", ")})` : ""}`);
  }
  parts.push("👀", "🚦");
  return parts.join(" │ ");
}

export function runSentence(run: RunLine): string {
  const p = run.position;
  const label = run.workflow.stages.find((s) => s.id === p.stage)?.label ?? p.stage ?? "";
  const lead =
    p.stop === "stage"
      ? `${label}, attempt ${p.attempt}.`
      : p.stop === "answer"
        ? `Waiting for ${p.waitsOn ?? "your answer"}${label ? ` in ${label}` : ""}.`
        : p.stop === "quota"
          ? `Waiting for ${p.waitsOn ?? "quota"}.`
          : p.stop === "queue"
            ? `Queued${p.waitsOn ? `, waits for ${p.waitsOn}` : ""}.`
            : p.stop === "look"
              ? "Waiting for your approval."
              : p.stop === "landing"
                ? "In the landing queue."
                : p.stop === "landed"
                  ? "Landed."
                  : p.stop === "failed"
                    ? `Failed${label ? ` in ${label}` : ""}.`
                    : p.stop === "setup"
                      ? "Setting up the sandbox."
                      : "Stopped.";
  const when = run.startedAt ? ` Started ${hhmm(run.startedAt)}${run.expectedEndAt ? `, usual finish ~${hhmm(run.expectedEndAt)}` : ""}.` : "";
  return lead + when;
}

function card(run: RunLine, o: RunLineOptions): HTMLElement {
  const c = el("div", "yr-card");
  c.setAttribute("role", "tooltip");
  const mode = run.mode === "fresh" ? "📦" : run.mode === "pool" ? "♨️" : "";
  const head = [run.ticket.id, versionTag(run), [run.slot, mode].filter(Boolean).join(" "), run.plan, run.model].filter(Boolean).join(" · ");
  c.append(el("div", "yr-c-head", head), el("div", "yr-c-sentence", runSentence(run)), el("div", "yr-c-stages", stageLines(run)));
  for (const w of o.warnings ?? []) c.append(el("div", "yr-c-warn", `${warningIcon(w.kind)} ${w.text}`));
  return c;
}

/** The one shared ticket line (Briefing "Moving", Floor rows). */
export function runLine(run: RunLine, o: RunLineOptions): HTMLElement {
  const row = el("div", "yr");
  row.dataset.run = run.id;
  row.dataset.stop = run.position.stop;
  row.tabIndex = 0;
  row.setAttribute("role", "button");
  const p = run.position;

  const slot = el("span", "yr-slot", o.showSlot === false ? "" : (run.slot ?? ""));
  const state = el("span", "yr-state", stateEmoji(run, o.stuck));
  const tk = el("span", "yr-ticket");
  tk.append(el("b", "yr-id", run.ticket.id), " ", el("span", "yr-title", ellipsis(run.ticket.title)));
  tk.title = run.ticket.title;
  const stageLabel = p.stage ? `${p.stage}${p.attempt > 1 ? sup(p.attempt) : ""}` : p.stop;
  const stage = el("span", "yr-stage", stageLabel);
  const usual = run.baseline?.run.activeSec?.p50;
  const time = el("span", "yr-time", `${fmtDur(run.activeSec)}${usual ? ` ~${fmtDur(usual)}` : ""}`);
  row.append(slot, state, tk, track(run, o.stuck), stage, time, burnMeter(run, o.unit));
  const tag = el("span", "yr-ver");
  if (!run.workflow.isDefault) tag.textContent = `${run.workflow.experiment ? "🧪 " : ""}${versionTag(run)}`;
  row.append(tag);

  let timer: ReturnType<typeof setTimeout> | undefined;
  let pop: HTMLElement | undefined;
  const show = () => {
    if (!pop) {
      pop = card(run, o);
      row.append(pop);
    }
    pop.hidden = false;
  };
  const hide = () => {
    clearTimeout(timer);
    if (pop) pop.hidden = true;
  };
  row.addEventListener("mouseenter", () => {
    clearTimeout(timer);
    timer = setTimeout(show, 150);
  });
  row.addEventListener("mouseleave", hide);
  row.addEventListener("focus", () => {
    clearTimeout(timer);
    show();
  });
  row.addEventListener("blur", hide);
  row.addEventListener("click", (e) => {
    if (!(e.target as HTMLElement).closest("button")) o.onOpen?.(run.id);
  });
  row.addEventListener("keydown", (e) => {
    if (e.key === "Enter") o.onOpen?.(run.id);
    if (e.key === "Escape") hide();
  });
  return row;
}
