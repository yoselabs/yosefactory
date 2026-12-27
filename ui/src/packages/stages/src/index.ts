export type StageState = "pending" | "running" | "done" | "failed" | "back";
export interface Stage {
  id: string;
  label: string;
  state: StageState;
  attempts: number;
  ms?: number;
  cost?: number;
  fails?: number;
  note?: string;
  /** true = behaved as expected. */
  proof?: { before: boolean | null; after: boolean | null };
}
export interface StagesOptions {
  stages: Stage[];
  selected?: string | null;
  onSelect(id: string | null): void;
}
export interface Stages {
  update(stages: Stage[]): void;
  select(id: string | null): void;
}

const MARK: Record<StageState, string> = { done: "✓", running: "◐", failed: "✗", pending: "○", back: "↩" };

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

export function fmtTime(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(s / 3600)}h${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`;
}

/** Proof is broken only when the test passed before the fix. An expected failure is never red. */
function proofBroken(s: Stage): boolean {
  return s.proof?.before === false;
}

function markOf(s: Stage): string {
  if (s.proof) {
    if (proofBroken(s)) return "?";
    if (s.proof.before === true && s.proof.after === true) return "✓";
    if (s.proof.before === true) return "✗→…";
  }
  return MARK[s.state];
}

function proofDetail(s: Stage): string {
  const p = s.proof!;
  if (p.before === false) return "Test passed before the fix: not a reproduction ✗";
  const b = p.before === true ? "✓" : "…";
  const a = p.after === true ? "✓" : p.after === false ? "✗" : "…";
  return `Test fails before the fix ${b} · passes after ${a}`;
}

function detailOf(s: Stage): { text: string; bad: boolean } {
  if (s.state === "failed") return { text: s.note ? `${s.label} failed · ${s.note}` : `${s.label} failed`, bad: true };
  if (s.proof) return { text: proofDetail(s), bad: proofBroken(s) };
  const parts = [s.label];
  if (s.attempts > 0) parts.push(`try ${s.attempts}`);
  if (s.ms !== undefined) parts.push(fmtTime(s.ms));
  if (s.cost !== undefined) parts.push(`$${s.cost.toFixed(2)}`);
  if (s.note) parts.push(s.note);
  return { text: parts.join(" · "), bad: false };
}

function titleOf(s: Stage): string {
  const state = proofBroken(s) ? "proof broken" : s.state === "back" ? "sent back" : s.state;
  return `${s.label}: ${state}${s.attempts > 1 ? `, attempt ${s.attempts}` : ""}`;
}

/** The stage stepper: one row of chips, one detail line for the selected stage. */
export function stages(root: HTMLElement, opts: StagesOptions): Stages {
  let list = opts.stages;
  let selected: string | null = opts.selected ?? null;
  root.classList.add("ys2");
  const row = el("div", "ys2-row");
  const detail = el("div", "ys2-detail");
  detail.setAttribute("aria-live", "polite");
  root.append(row, detail);

  const focusStage = (): Stage | undefined =>
    list.find((s) => s.state === "failed") ?? list.find((s) => s.id === selected) ?? list.find((s) => s.state === "running") ?? list[list.length - 1];

  function choose(id: string | null): void {
    selected = id;
    render();
    opts.onSelect(id);
  }

  function render(): void {
    if (selected !== null && !list.some((s) => s.id === selected)) selected = null;
    row.replaceChildren();
    for (const s of list) {
      const broken = proofBroken(s);
      const b = el("button", "ys2-chip");
      b.type = "button";
      b.dataset.state = s.state;
      if (broken) b.dataset.tone = "bad";
      b.title = titleOf(s);
      b.setAttribute("aria-pressed", String(selected === s.id));
      b.append(el("span", "ys2-mark", markOf(s)), el("span", "ys2-label", s.label));
      if (s.attempts > 1) b.append(el("span", "ys2-att", `·${s.attempts}`));
      b.addEventListener("click", () => choose(selected === s.id ? null : s.id));
      row.append(b);
    }
    const sel = list.find((s) => s.id === selected);
    if (sel) {
      const pill = el("button", "ys2-pill", `${sel.label} only ✕`);
      pill.type = "button";
      pill.title = `Show all stages again (now showing ${sel.label} only)`;
      pill.addEventListener("click", () => choose(null));
      row.append(pill);
    }
    const f = focusStage();
    const d = f ? detailOf(f) : { text: "", bad: false };
    detail.textContent = d.text;
    if (d.bad) detail.dataset.tone = "bad";
    else delete detail.dataset.tone;
  }

  render();
  return {
    update(next) {
      list = next;
      render();
    },
    select(id) {
      selected = id;
      render();
    },
  };
}

export interface RunPlace {
  where: "direct" | "sandbox";
  source: "default" | "yose.toml";
  ok: boolean;
}

/** Run mode badge: a small outline text pill. Direct is the default, so on cards (compact) it is not drawn. */
export function runPlace(place: RunPlace, opts?: { compact?: boolean }): HTMLElement {
  const e = el("span", "ys2-place");
  if (place.where === "direct") {
    if (opts?.compact) {
      e.hidden = true;
      return e;
    }
    e.dataset.where = "direct";
    e.textContent = "direct";
    e.title = `Runs on this PC as you, no sandbox. ${place.source === "yose.toml" ? "Set by yose.toml." : "Default: this project has no yose.toml setting."}`;
    return e;
  }
  e.dataset.where = "sandbox";
  e.dataset.ok = String(place.ok);
  if (place.ok) {
    e.textContent = "sandbox";
    e.title = "Agent commands run in a sandbox. Set by yose.toml on the base branch. The check step still runs directly.";
  } else {
    e.textContent = "sandbox ✗";
    e.title = "Sandbox could not start, so the run stopped. Nothing ran outside it.";
  }
  return e;
}
