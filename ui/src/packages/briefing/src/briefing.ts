import {
  ACTION_LABEL,
  burnRatio,
  type DayCounts,
  fmtDur,
  type HoldQuestion,
  type RunLine,
  rankWarnings,
  sentence,
  type Warning,
  type WarningAction,
  warningIcon,
} from "@yose/contract";
import { type Hold, hold } from "@yose/hold";
import type { Day } from "./fixture";
import { runLine } from "./runline";

export interface BriefingOptions {
  onOpen(runId: string, focus?: { warning?: string; stage?: string }): void;
  onWarning(w: Warning, verdict: "expected" | "real", action?: WarningAction): void;
  onAnswer(q: HoldQuestion, answer: string): void;
  onUndo?(pr: number): void;
  onFloor?(): void;
  onTrials?(): void;
  /** The owner's last look as a clock time, "23:40". */
  sinceLabel?: string;
}
export interface Briefing {
  update(day: Day, needs: HoldQuestion[]): void;
  tick(): void;
}

const el = <K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
};
const button = (label: string, onClick: () => void, cls?: string, title?: string): HTMLButtonElement => {
  const b = el("button", cls, label);
  b.type = "button";
  b.onclick = onClick;
  if (title) b.title = title;
  return b;
};
const hhmm = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5);

const NEED_ORDER: Record<string, number> = { gate: 0, question: 2 };
const MAX_MOVING = 8;
const NEEDS_SHOWN = 5;
const STRIP_CAP = 3;
const STRIP_MAX = 8;
const ACTIVE = new Set(["stage", "answer", "setup"]);

/** The Briefing: the sentence, what needs the owner, what looks off, where every ticket is. Intents out, nothing decided here. */
export function briefing(root: HTMLElement, opts: BriefingOptions): Briefing {
  root.classList.add("yb");
  const sentenceEl = el("div", "yb-sentence");
  const dot = el("span", "yb-dot");
  const sentenceText = el("span");
  sentenceEl.append(dot, sentenceText);

  const needsSec = el("section", "yb-needs");
  const needsHead = el("h2");
  const holdHost = el("div");
  const needsMore = el("button", "yb-quiet");
  needsMore.type = "button";
  needsSec.append(needsHead, holdHost, needsMore);
  const inbox: Hold = hold(holdHost, { questions: [], onAnswer: (q, a) => opts.onAnswer(q, a) });

  const offSec = el("section", "yb-off");
  const movingSec = el("section", "yb-moving");
  const landedSec = el("section", "yb-landed-sec");
  const plansSec = el("section", "yb-plans");
  root.append(sentenceEl, needsSec, offSec, movingSec, landedSec, plansSec);

  let day: Day | undefined;
  let needs: HoldQuestion[] = [];
  let expandedOff = false;
  let expandedNeeds = false;
  needsMore.onclick = () => {
    expandedNeeds = !expandedNeeds;
    renderNeeds();
  };

  const shownNeeds = (): HoldQuestion[] =>
    needs
      .filter((q) => q.kind !== "stuck")
      .sort((a, b) => (NEED_ORDER[a.kind ?? "question"] ?? 2) - (NEED_ORDER[b.kind ?? "question"] ?? 2) || (a.since ?? 0) - (b.since ?? 0));

  function renderNeeds(): void {
    const all = shownNeeds();
    const open = all.filter((q) => q.answer === undefined);
    needsSec.hidden = all.length === 0;
    needsHead.textContent = `Needs you · ${open.length}`;
    const list = expandedNeeds ? all : all.slice(0, NEEDS_SHOWN);
    inbox.update(list);
    needsMore.hidden = all.length <= NEEDS_SHOWN;
    needsMore.textContent = expandedNeeds ? "fewer" : `+${all.length - NEEDS_SHOWN} more`;
  }

  function bar(w: Warning): HTMLElement | null {
    if (w.value === undefined || !w.usual) return null;
    const b = el("span", "yr-bar");
    const scale = w.usual * 2;
    const f = el("span", "yr-fill");
    f.style.width = `${Math.round(Math.min(1, w.value / scale) * 100)}%`;
    const t = el("span", "yr-tick");
    t.style.left = "50%";
    b.append(f, t);
    if (w.p90) {
      const t2 = el("span", "yr-tick yr-p90");
      t2.style.left = `${Math.round(Math.min(1, w.p90 / scale) * 100)}%`;
      b.append(t2);
    }
    return b;
  }

  function offRow(w: Warning, more: number, now: number): HTMLElement {
    const row = el("div", "yb-off-row");
    row.dataset.severity = w.severity;
    row.dataset.warning = w.id;
    const text = el("span", "yb-off-text", w.text);
    text.title = w.text;
    if (more) text.append(el("span", "yb-more", `+${more}`));
    const b = bar(w);
    const age = el("span", "yb-age", fmtDur(Math.max(0, now - w.since)));
    const btns = el("span", "yb-btns");
    const focusRun = w.run ?? w.runs?.[0];
    if (focusRun) btns.append(button("👁", () => opts.onOpen(focusRun, { warning: w.id, stage: w.stage }), "yb-eye", "Evidence"));
    btns.append(button(w.kind === "stuck" ? "Wait" : "✓ Expected", () => opts.onWarning(w, "expected"), "yb-expected"));
    const action = w.actions[0];
    if (action) btns.append(button(ACTION_LABEL[action], () => opts.onWarning(w, "real", action), "yb-confirm"));
    row.append(el("span", "yb-emoji", warningIcon(w.kind)), text, b ?? el("span"), age, btns);
    return row;
  }

  function renderOff(ranked: { w: Warning; more: number }[], now: number): void {
    offSec.hidden = ranked.length === 0;
    if (!ranked.length) {
      offSec.replaceChildren();
      return;
    }
    const cap = expandedOff ? STRIP_MAX : STRIP_CAP;
    const h = el("h2", undefined, `Looks off · ${ranked.length}`);
    const rows = ranked.slice(0, cap).map(({ w, more }) => offRow(w, more, now));
    const extra: HTMLElement[] = [];
    if (ranked.length > STRIP_CAP) {
      const hidden = ranked.length - STRIP_CAP;
      extra.push(
        button(
          expandedOff ? "fewer" : `+${hidden} quieter`,
          () => {
            expandedOff = !expandedOff;
            renderOff(ranked, now);
          },
          "yb-quiet",
        ),
      );
    }
    offSec.replaceChildren(h, ...rows, ...extra);
  }

  function renderMoving(d: Day, ranked: { w: Warning; more: number }[]): void {
    const active = d.runs.filter((r) => !["landed", "stopped"].includes(r.position.stop));
    const ratio = (r: RunLine) => burnRatio(r);
    const sorted = [...active].sort((a, b) => (ratio(b) ?? -1) - (ratio(a) ?? -1));
    const h = el("h2", undefined, `Moving · ${active.length}`);
    const rows = sorted.slice(0, MAX_MOVING).map((r) => {
      const ws = d.warnings.filter((w) => !w.dismissed && (w.run === r.id || w.runs?.includes(r.id)));
      return runLine(r, { now: d.now, stuck: ws.some((w) => w.kind === "stuck"), warnings: ws, onOpen: (id) => opts.onOpen(id) });
    });
    const out: HTMLElement[] = [h, ...rows];
    if (active.length > MAX_MOVING) out.push(button(`all ${active.length} on the Floor →`, () => opts.onFloor?.(), "yb-quiet yb-floor"));
    if (d.queue.length) {
      const q = el("div", "yb-queue");
      d.queue.forEach((c, i) => {
        const chip = el(
          "span",
          "yb-chip",
          `${i === 0 ? "⏳ " : ""}${c.id}${c.waitsOn && c.waitsOn !== "slot" ? ` (waits ${c.waitsOn})` : ""}${c.preflight ? " 🛫" : ""}${i < d.queue.length - 1 ? " ·" : ""}`,
        );
        chip.title = c.title;
        q.append(chip, document.createTextNode(" "));
      });
      out.push(q);
    }
    void ranked;
    movingSec.hidden = out.length === 1;
    movingSec.replaceChildren(...out);
  }

  function renderLanded(d: Day): void {
    const rows: HTMLElement[] = [];
    if (d.landed.length) {
      const line = el("div", "yb-line");
      line.append(el("span", undefined, `✅ ${d.landed.length} landed${opts.sinceLabel ? ` since ${opts.sinceLabel}` : ""}:`));
      for (const l of d.landed) {
        const s = el("span", "yb-landed");
        s.append(el("span", undefined, l.id));
        if (opts.onUndo) s.append(button("Undo", () => opts.onUndo?.(l.pr), "yb-undo"));
        line.append(" ", s);
      }
      rows.push(line);
    }
    if (d.sentBack.length) rows.push(el("div", "yb-line", `↩ ${d.sentBack.length} sent back (${d.sentBack.map((s) => s.reason).join("; ")})`));
    if (d.experiment) {
      const line = el("div", "yb-line");
      line.append(
        el("span", undefined, `🧪 ${d.experiment.name}: ${d.experiment.text}`),
        " ",
        button("→ Open", () => opts.onTrials?.(), "yb-link"),
      );
      rows.push(line);
    }
    landedSec.hidden = rows.length === 0;
    landedSec.replaceChildren(...rows);
  }

  function renderPlans(d: Day): void {
    plansSec.hidden = d.plans.length === 0;
    plansSec.replaceChildren(
      ...d.plans.map((p) =>
        el(
          "span",
          "yb-plan",
          `${p.icon} ${p.name} 5h ${p.pct === null ? "?" : `${p.pct}%`}${p.resetsAt ? ` ↻${hhmm(p.resetsAt)}` : ""} · wk ${p.weekPct === null ? "?" : `${p.weekPct}%`}`,
        ),
      ),
    );
  }

  function render(withNeeds: boolean): void {
    if (!day) return;
    const d = day;
    const ranked = rankWarnings(d.warnings);
    const open = shownNeeds().filter((q) => q.answer === undefined);
    const waiting = d.runs.filter((r) => r.position.stop === "quota");
    const wake = waiting.map((r) => d.plans.find((p) => r.plan?.includes(p.name))?.resetsAt).filter((t): t is number => t !== undefined);
    const counts: DayCounts = {
      running: d.runs.filter((r) => ACTIVE.has(r.position.stop)).length,
      needs: open.length,
      off: ranked.length,
      waitingQuota: waiting.length,
      wakeAt: wake.length ? Math.min(...wake) : undefined,
      queued: d.queue.length,
      landed: d.landed.length,
      sentBack: d.sentBack.length,
      costUsd: d.today.costUsd,
      freshTokens: d.today.freshTokens,
    };
    sentenceText.textContent = sentence(counts, opts.sinceLabel);
    const red = open.some((q) => q.since !== undefined && d.now - q.since > 30 * 60) || ranked.some((r) => r.w.severity === "bad");
    dot.dataset.tone =
      counts.running === 0 && !counts.needs && !counts.off
        ? "grey"
        : red
          ? "red"
          : counts.off
            ? "amber"
            : counts.needs
              ? "amber"
              : counts.running === 0
                ? "grey"
                : "green";
    if (withNeeds) renderNeeds();
    renderOff(ranked, d.now);
    renderMoving(d, ranked);
    renderLanded(d);
    renderPlans(d);
  }

  return {
    update(d, n) {
      day = d;
      needs = n;
      render(true);
    },
    tick() {
      render(false);
    },
  };
}
