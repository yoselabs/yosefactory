import { cacheRatio, contextShare, failureRate, health, type Health, type RunStatus } from "@yose/contract";

export interface StatusBar {
  update(s: RunStatus): void;
  /** Re-render time-dependent parts (silence, elapsed, running time). Call once a second. */
  tick(now: number): void;
}
export interface StatusOptions { done?: () => boolean; blocked?: () => boolean; quietAfter?: number; stuckAfter?: number; /** start with only the essentials (default true); a ▾ button opens every chip */ compact?: boolean }

export function fmtDuration(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`;
}
export function fmtCount(n: number | null): string {
  if (n === null) return "?";
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(n >= 1e4 ? 0 : 1)}k`;
  return String(n);
}
const pct = (x: number | null) => (x === null ? "?" : `${Math.round(x * 100)}%`);
const usd = (x: number | null | undefined) => (x === null || x === undefined ? "$?" : `$${x.toFixed(2)}`);

const LABEL: Record<Health, string> = { working: "working", quiet: "quiet", stuck: "maybe stuck", blocked: "waiting for you", done: "done" };

/**
 * The header of one agent: is it alive, what is it doing right now, how long has it run, what has it cost, how full is
 * its context, how much is left of THIS license. Numbers sit in chips with the exact figures in their tooltip.
 */
export function status(el: HTMLElement, initial: RunStatus, opts: StatusOptions = {}): StatusBar {
  let s = initial;
  let now = Date.now() / 1000;
  let compact = opts.compact ?? true;
  el.classList.add("ys");

  function chip(text: string, title?: string, tone?: "warn" | "bad"): HTMLElement {
    const c = document.createElement("span");
    c.className = "ys-chip";
    c.textContent = text;
    if (title) c.title = title;
    if (tone) c.dataset.tone = tone;
    return c;
  }
  function meter(label: string, value: number | null, title: string, invert = false): HTMLElement {
    const m = document.createElement("span");
    m.className = "ys-meter";
    m.title = title;
    const l = document.createElement("span");
    l.textContent = `${label} ${pct(value)}`;
    const bar = document.createElement("i");
    const fill = document.createElement("b");
    fill.style.width = `${Math.min(100, Math.round((value ?? 0) * 100))}%`;
    bar.append(fill);
    // context: filling up is bad; quota: running out is bad
    const bad = value !== null && (invert ? value < 0.1 : value > 0.9);
    const warn = value !== null && (invert ? value < 0.25 : value > 0.75);
    if (bad) m.dataset.tone = "bad";
    else if (warn) m.dataset.tone = "warn";
    m.append(l, bar);
    return m;
  }

  function render(): void {
    const h = health(s, now, { done: opts.done?.(), blocked: opts.blocked?.(), quietAfter: opts.quietAfter, stuckAfter: opts.stuckAfter });
    el.dataset.health = h;
    const top = document.createElement("div");
    top.className = "ys-top";
    const dot = document.createElement("span");
    dot.className = "ys-dot";
    dot.setAttribute("aria-hidden", "true");
    const word = document.createElement("strong");
    word.textContent = LABEL[h];
    const since = document.createElement("span");
    since.className = "ys-mut";
    since.textContent = h === "done" ? `ran ${fmtDuration(s.lastEventAt - s.startedAt)}` : `last activity ${fmtDuration(now - s.lastEventAt)} ago`;
    top.append(dot, word, since);
    if (s.running) {
      const r = document.createElement("span");
      r.className = "ys-run";
      r.textContent = `running ${s.running.text} · ${fmtDuration(now - s.running.startedAt)}`;
      top.append(r);
    }
    if (compact) {
      // the essentials stay visible: failures (only when there are some), context fill, cost
      const f = failureRate(s.commands);
      if (s.commands.failed > 0) top.append(chip(`❌ ${s.commands.failed}/${s.commands.total}`, `failed commands: ${s.commands.failed} of ${s.commands.total} (${pct(f)})`, f !== null && f > 0.3 ? "bad" : f !== null && f > 0.15 ? "warn" : undefined));
      top.append(meter("ctx", contextShare(s.context), `context window: ${s.context.used ?? "?"} of ${s.context.max ?? "?"} tokens`), chip(`💲 ${usd(s.costUsd)}`, "this run"));
    }
    const who = chip(`${s.harness} · ${s.model}${s.license ? ` · ${s.license}` : ""}`, "harness, model, license");
    who.classList.add("ys-who");
    top.append(who);
    const more = document.createElement("button");
    more.type = "button";
    more.className = "ys-more";
    more.textContent = compact ? "details ▾" : "details ▴";
    more.setAttribute("aria-expanded", String(!compact));
    more.onclick = () => { compact = !compact; render(); };
    top.append(more);
    if (compact) { el.replaceChildren(top); return; }

    const row = document.createElement("div");
    row.className = "ys-row";
    const fr = failureRate(s.commands);
    const cr = cacheRatio(s.tokens);
    const t = s.tokens;
    row.append(
      chip(`⏱ ${fmtDuration(now - s.startedAt)}`, "time since the run started"),
      chip(`🧠 ${s.turns.last === null ? "?" : fmtDuration(s.turns.last)} / median ${s.turns.median === null ? "?" : fmtDuration(s.turns.median)}`, "model response time: last and median"),
      chip(`❌ ${s.commands.failed}/${s.commands.total}`, `failed commands: ${s.commands.failed} of ${s.commands.total} (${pct(fr)})`, fr !== null && fr > 0.3 ? "bad" : fr !== null && fr > 0.15 ? "warn" : undefined),
      chip(`🔤 ${fmtCount(t.input)} in · ${fmtCount(t.output)} out · cached ${pct(cr)}`, `input ${t.input ?? "?"}, output ${t.output ?? "?"}, cache read ${t.cacheRead ?? "?"}, cache write ${t.cacheCreate ?? "?"}`),
      chip(`💲 ${usd(s.costUsd)}${s.sessionCostUsd !== undefined ? ` · session ${usd(s.sessionCostUsd)}` : ""}`, "this run · whole session"),
      chip(`🗜 ${s.compactions}`, "context compactions so far", s.compactions >= 3 ? "warn" : undefined),
      meter("ctx", contextShare(s.context), `context window: ${s.context.used ?? "?"} of ${s.context.max ?? "?"} tokens`),
    );
    if (s.quota) {
      const q = s.quota;
      const left = q.remaining !== null && q.total ? q.remaining / q.total : null;
      const reset = q.resetsAt ? `, resets in ${fmtDuration(q.resetsAt - now)}` : "";
      row.append(meter(q.label, left, `${q.remaining ?? "?"} of ${q.total ?? "?"} left${reset}`, true));
    }
    el.replaceChildren(top, row);
  }

  render();
  return { update(n) { s = n; render(); }, tick(n) { now = n; render(); } };
}
