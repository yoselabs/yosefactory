import { cacheRatio, contextShare, health, problems, type Health, type Problem, type RunStatus } from "@yose/contract";

export interface StatusBar {
  update(s: RunStatus): void;
  /** Re-render time-dependent parts (silence, elapsed, running time). Call once a second. */
  tick(now: number): void;
}
export interface StatusOptions { done?: () => boolean; blocked?: () => boolean; quietAfter?: number; stuckAfter?: number }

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

const LABEL: Record<Health, string> = { working: "Working", quiet: "Quiet", stuck: "Maybe stuck", blocked: "Waiting for you", done: "Done" };

/** One plain sentence for what the agent is doing right now. */
export function doing(s: RunStatus, now: number, h: Health): string {
  if (h === "done") return `Finished after ${fmtDuration(s.lastEventAt - s.startedAt)}`;
  if (h === "blocked") return "Waiting for your answer";
  if (s.running) return `Running ${s.running.text} for ${fmtDuration(now - s.running.startedAt)}`;
  return `Waiting for the model for ${fmtDuration(now - s.lastEventAt)}`;
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

/**
 * The header of one agent, in three layers so nothing shouts until it matters:
 *   1. a sentence: how it is (a heartbeat dot and a word) and what it is doing right now, plus a problems button;
 *   2. a quiet line: who runs it, how full its context is, what it cost;
 *   3. on request, a plain two-column list of every number (tokens, cache, speed, compactions, quota).
 * The problems button shows only a count; clicking it lists each problem in a sentence with the commands behind it.
 * Exact figures sit in tooltips. Unknown numbers read `?`, never 0.
 */
export function status(root: HTMLElement, initial: RunStatus, opts: StatusOptions = {}): StatusBar {
  let s = initial;
  let now = Date.now() / 1000;
  let details = false;
  let showProblems = false;
  root.classList.add("ys");

  function meter(label: string, value: number | null, title: string, invert = false): HTMLElement {
    const m = el("span", "ys-meter");
    m.title = title;
    const bar = el("i");
    const fill = el("b");
    fill.style.width = `${Math.min(100, Math.round((value ?? 0) * 100))}%`;
    bar.append(fill);
    const bad = value !== null && (invert ? value < 0.1 : value > 0.9);
    const warn = value !== null && (invert ? value < 0.25 : value > 0.75);
    if (bad) m.dataset.tone = "bad";
    else if (warn) m.dataset.tone = "warn";
    m.append(`${label} `, bar, ` ${pct(value)}`);
    return m;
  }

  function problemPanel(ps: Problem[]): HTMLElement {
    const panel = el("div", "ys-problems");
    for (const p of ps) {
      const item = el("div", "ys-problem");
      item.dataset.severity = p.severity;
      item.append(el("strong", undefined, p.title), el("div", "ys-mut", p.detail));
      if (p.items?.length) {
        const ul = el("ul");
        for (const t of p.items) ul.append(el("li", undefined, t));
        item.append(ul);
      }
      panel.append(item);
    }
    return panel;
  }

  function render(): void {
    const h = health(s, now, { done: opts.done?.(), blocked: opts.blocked?.(), quietAfter: opts.quietAfter, stuckAfter: opts.stuckAfter });
    root.dataset.health = h;
    const ps = problems(s, now, h);

    // 1. the sentence
    const top = el("div", "ys-top");
    top.append(el("span", "ys-dot"), el("strong", undefined, LABEL[h]), el("span", "ys-now", doing(s, now, h)));
    const warn = el("button", "ys-warn");
    warn.type = "button";
    if (ps.length) {
      warn.dataset.severity = ps.some((p) => p.severity === "bad") ? "bad" : "warn";
      warn.textContent = `⚠ ${ps.length}`;
      warn.title = `${ps.length} ${ps.length === 1 ? "problem" : "problems"}: click to list`;
      warn.setAttribute("aria-expanded", String(showProblems));
      warn.onclick = () => { showProblems = !showProblems; render(); };
    } else {
      warn.textContent = "✓";
      warn.title = "no problems";
      warn.disabled = true;
    }
    top.append(warn);

    // 2. the glyph line: an emoji and a number each, exact values in the tooltip; unknown reads ?
    const meta = el("div", "ys-meta");
    const chip = (glyph: string, text: string, title: string, cls = "ys-chip"): HTMLElement => {
      const c = el("span", cls, `${glyph} ${text}`);
      c.title = title;
      return c;
    };
    const t0 = s.tokens;
    const act = s.activeSec !== undefined ? s.activeSec : now - s.startedAt;
    meta.append(
      chip("🤖", `${s.model} · ${s.harness}`, `${s.harness} · ${s.model}${s.license ? ` · ${s.license}` : ""}`),
      meter("🧠", contextShare(s.context), `context window: ${s.context.used ?? "?"} of ${s.context.max ?? "?"} tokens`),
      chip("🗜", s.compactions === null ? "?" : String(s.compactions), s.compactions === null ? "compactions: not reported" : `compacted ${s.compactions} time${s.compactions === 1 ? "" : "s"}`),
      chip("♻", pct(cacheRatio(t0)), `cached input: read ${t0.cacheRead ?? "?"}, written ${t0.cacheCreate ?? "?"}, fresh ${t0.input ?? "?"}`),
      chip("💲", usd(s.costUsd).slice(1), `this run ${usd(s.costUsd)}${s.sessionCostUsd !== undefined ? `, whole session ${usd(s.sessionCostUsd)}` : ""}`),
      chip("⏱", fmtDuration(act), `started ${fmtDuration(now - s.startedAt)} ago${s.activeSec !== undefined ? `; ${fmtDuration(s.activeSec)} of it the agent was working` : ""}`),
    );
    const more = el("button", "ys-more", details ? "▴" : "▾");
    more.title = "every number";
    more.type = "button";
    more.setAttribute("aria-expanded", String(details));
    more.onclick = () => { details = !details; render(); };
    meta.append(more);

    const parts: HTMLElement[] = [top, meta];
    if (showProblems && ps.length) parts.push(problemPanel(ps));

    // 3. every number, plain
    if (details) {
      const t = s.tokens;
      const rows: [string, string, string?][] = [
        ["Model speed", `${s.turns.last === null ? "?" : fmtDuration(s.turns.last)} last, ${s.turns.median === null ? "?" : fmtDuration(s.turns.median)} typical`, "how long the model takes to answer"],
        ["Tokens", `${fmtCount(t.input)} in, ${fmtCount(t.output)} out`, `input ${t.input ?? "?"}, output ${t.output ?? "?"}`],
        ["Cached", `${pct(cacheRatio(t))} of input`, `cache read ${t.cacheRead ?? "?"}, cache write ${t.cacheCreate ?? "?"}`],
        ["Commands", `${s.commands.total} run, ${s.commands.failed} failed`],
        ["Compactions", s.compactions === null ? "?" : String(s.compactions)],
        ["Cost", `${usd(s.costUsd)} this run${s.sessionCostUsd !== undefined ? `, ${usd(s.sessionCostUsd)} whole session` : ""}`],
      ];
      for (const q of s.quota ?? []) {
        const left = q.remaining !== null && q.total ? q.remaining / q.total : null;
        rows.push([`Left: ${q.label}`, pct(left), `${q.remaining ?? "?"} of ${q.total ?? "?"}${q.resetsAt ? `, resets in ${fmtDuration(q.resetsAt - now)}` : ""}`]);
      }
      const dl = el("dl", "ys-grid");
      for (const [k, v, title] of rows) {
        const dt = el("dt", undefined, k);
        const dd = el("dd", undefined, v);
        if (title) dd.title = title;
        dl.append(dt, dd);
      }
      parts.push(dl);
    }
    root.replaceChildren(...parts);
  }

  render();
  return { update(n) { s = n; render(); }, tick(n) { now = n; render(); } };
}
