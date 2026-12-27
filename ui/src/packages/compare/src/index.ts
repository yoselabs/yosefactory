export interface Stage {
  name: string;
  state: "ok" | "failed" | "retried" | "skipped";
  sec: number;
}
export interface Trial {
  id: string;
  n: number;
  workflow: string;
  outcome: "landed" | "failed" | "running" | "stopped";
  sec: number;
  costUsd: number | null;
  freshTokens: number | null;
  failedCommands: number;
  attempts: number;
  stages: Stage[];
  drift?: string;
  filesChanged?: number;
  failedAt?: string;
}
export interface Diff {
  label: string;
  a: string;
  b: string;
  better?: "a" | "b";
}
export interface Compare {
  caseId: string;
  title: string;
  a: Trial;
  b: Trial;
  diffs: Diff[];
  winner?: "a" | "b";
}
export interface CompareOptions {
  onPick(trialId: string): void;
  onOpen(trialId: string): void;
}
export interface CompareCube {
  update(data: Compare): void;
}

export function fmtTime(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}s`;
  if (s < 600 && s % 60 !== 0) return `${Math.floor(s / 60)}m${String(s % 60).padStart(2, "0")}s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}
export function fmtTokens(n: number): string {
  if (n < 1000) return String(n);
  if (n < 1e6) return `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return `${(n / 1e6).toFixed(1).replace(/\.0$/, "")}M`;
}
export const fmtCost = (usd: number): string => `$${usd.toFixed(2)}`;

/** Suggested winner: landed beats not landed, then fewer failed commands, then lower known cost. Ties give null. */
export function suggest(a: Trial, b: Trial): "a" | "b" | null {
  const la = a.outcome === "landed",
    lb = b.outcome === "landed";
  if (la !== lb) return la ? "a" : "b";
  if (a.failedCommands !== b.failedCommands) return a.failedCommands < b.failedCommands ? "a" : "b";
  if (a.costUsd !== null && b.costUsd !== null && a.costUsd !== b.costUsd) return a.costUsd < b.costUsd ? "a" : "b";
  return null;
}

const OUT: Record<Trial["outcome"], string> = { landed: "Landed", failed: "Failed", running: "Running", stopped: "Stopped" };
const retries = (t: Trial) => Math.max(1, t.attempts - 1);
const times = (n: number) => (n === 1 ? "once" : n === 2 ? "twice" : `${n} times`);

export function makeDiffs(a: Trial, b: Trial): Diff[] {
  const out: Diff[] = [];
  if (a.outcome !== b.outcome) {
    const s = suggest(a, b);
    out.push({ label: "Outcome", a: OUT[a.outcome], b: OUT[b.outcome], ...(s && (a.outcome === "landed" || b.outcome === "landed") ? { better: s } : {}) });
  }
  if (a.sec !== b.sec) {
    const w = a.sec < b.sec ? "a" : "b";
    out.push({ label: "Time", a: `${fmtTime(Math.abs(a.sec - b.sec))} faster (${w.toUpperCase()})`, b: "", better: w });
  }
  if (a.costUsd !== null && b.costUsd !== null && a.costUsd !== b.costUsd) {
    const w = a.costUsd < b.costUsd ? "a" : "b";
    out.push({ label: "Cost", a: `${fmtCost(Math.abs(a.costUsd - b.costUsd))} cheaper (${w.toUpperCase()})`, b: "", better: w });
  }
  const names = (t: Trial) => t.stages.map((s) => s.name);
  const notes: string[] = [];
  for (const [t, o, L] of [
    [b, a, "B"],
    [a, b, "A"],
  ] as const) {
    const added = names(t).filter((n) => !names(o).includes(n));
    if (added.length) notes.push(`${L} added ${added.join(", ")}`);
  }
  for (const [t, L] of [
    [a, "A"],
    [b, "B"],
  ] as const) {
    for (const s of t.stages) if (s.state === "retried") notes.push(`${L} retried ${s.name} ${times(retries(t))}`);
  }
  if (notes.length) out.push({ label: "Stages", a: notes.join("; "), b: "" });
  if (a.filesChanged !== undefined && b.filesChanged !== undefined && a.filesChanged !== b.filesChanged)
    out.push({ label: "Files", a: `${a.filesChanged} changed`, b: `${b.filesChanged} changed` });
  if (a.failedCommands !== b.failedCommands)
    out.push({ label: "Failed commands", a: String(a.failedCommands), b: String(b.failedCommands), better: a.failedCommands < b.failedCommands ? "a" : "b" });
  return out.slice(0, 6);
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function stageText(t: Trial): string {
  return t.stages
    .map((s) => {
      if (s.state === "ok") return `${s.name} ✓`;
      if (s.state === "failed") return `${s.name} ❌`;
      if (s.state === "retried") return `${s.name} ↻${retries(t)}`;
      return `${s.name} –`;
    })
    .join(" · ");
}

export function compare(root: HTMLElement, data: Compare, opts: CompareOptions): CompareCube {
  root.classList.add("ycmp");

  function metric(label: string, v: number | null, other: number | null, fmt: (n: number) => string): HTMLElement {
    const row = el("div", "ycmp-m");
    const val = el("span", "ycmp-v", v === null ? "?" : fmt(v));
    if (v !== null && other !== null && v < other) val.classList.add("ycmp-best");
    const bar = el("div", "ycmp-bar");
    if (v !== null) {
      const max = Math.max(v, other ?? 0);
      const fill = el("i");
      fill.style.width = `${max > 0 ? (v / max) * 100 : 0}%`;
      bar.append(fill);
    }
    row.append(el("span", "ycmp-k", label), bar, val);
    return row;
  }

  function column(t: Trial, o: Trial, side: "a" | "b", s: { sug: "a" | "b" | null; blocked: string; winner?: "a" | "b" }): HTMLElement {
    const L = side.toUpperCase();
    const col = el("section", "ycmp-col");
    col.dataset.side = side;
    if (s.winner && s.winner !== side) col.dataset.dim = "1";
    col.append(el("div", "ycmp-wf", `${L} · ${t.workflow}`));
    const out = el(
      "div",
      "ycmp-out",
      t.outcome === "landed" ? "✅ Landed" : t.outcome === "failed" ? `❌ Failed${t.failedAt ? ` at ${t.failedAt}` : ""}` : OUT[t.outcome],
    );
    out.dataset.outcome = t.outcome;
    col.append(out);
    col.append(metric("Time", t.sec, o.sec, fmtTime), metric("Cost", t.costUsd, o.costUsd, fmtCost), metric("Tokens", t.freshTokens, o.freshTokens, fmtTokens));
    col.append(el("div", "ycmp-fc", `${t.failedCommands} failed command${t.failedCommands === 1 ? "" : "s"}`));
    col.append(el("div", "ycmp-stages", stageText(t)));
    const btns = el("div", "ycmp-btns");
    const pick = el("button", "ycmp-pick", `Pick ${L}`);
    pick.type = "button";
    if (s.blocked) {
      pick.disabled = true;
      pick.title = s.blocked;
    } else if (s.sug === side && !s.winner) pick.dataset.primary = "1";
    pick.onclick = () => opts.onPick(t.id);
    const open = el("button", "ycmp-open", "Open run");
    open.type = "button";
    open.onclick = () => opts.onOpen(t.id);
    btns.append(pick, open);
    col.append(btns);
    return col;
  }

  function render(d: Compare): void {
    root.replaceChildren();
    const head = el("div", "ycmp-title");
    head.append(el("b", undefined, d.title), el("span", "ycmp-mut", ` · case ${d.caseId} · `));
    const drifts = [d.a.drift, d.b.drift].filter(Boolean) as string[];
    if (drifts.length) {
      const w = el("span", "ycmp-warn", `⚠ Starts differ: ${drifts.join("; ")}. Not a fair comparison.`);
      w.dataset.drift = "1";
      head.append(w);
    } else head.append(el("span", "ycmp-mut", "same start ✓"));
    root.append(head);

    const running = (
      [
        ["A", d.a],
        ["B", d.b],
      ] as const
    )
      .filter(([, t]) => t.outcome === "running")
      .map(([L]) => L);
    const blocked = running.length ? `${running.join(" and ")} still running` : "";
    const sug = suggest(d.a, d.b);
    const cols = el("div", "ycmp-cols");
    cols.append(column(d.a, d.b, "a", { sug, blocked, winner: d.winner }), column(d.b, d.a, "b", { sug, blocked, winner: d.winner }));
    root.append(cols);

    if (blocked) root.append(el("div", "ycmp-note", blocked));
    if (d.winner) {
      const bar = el("div", "ycmp-picked", `${d.winner.toUpperCase()} picked · `);
      const undo = el("button", "ycmp-undo", "Undo");
      undo.type = "button";
      undo.onclick = () => opts.onPick("");
      bar.append(undo);
      root.append(bar);
    }

    const diffs = el("div", "ycmp-diffs");
    diffs.append(el("div", "ycmp-h", "What differed"));
    if (!d.diffs.length) diffs.append(el("div", "ycmp-none", "No meaningful difference."));
    else {
      const ul = el("ul");
      const list = d.diffs.slice(0, 6);
      const oi = list.findIndex((x) => x.label.toLowerCase() === "outcome");
      if (oi > 0) list.unshift(list.splice(oi, 1)[0]!);
      for (const x of list) {
        const li = el("li");
        li.append(el("b", undefined, x.label), el("span", undefined, x.b === "" ? ` ${x.a}` : ` ${x.a} vs ${x.b}`));
        if (x.better) li.dataset.better = x.better;
        ul.append(li);
      }
      diffs.append(ul);
    }
    root.append(diffs);
  }

  render(data);
  return { update: render };
}
