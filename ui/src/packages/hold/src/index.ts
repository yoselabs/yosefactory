import type { HoldQuestion } from "@yose/contract";

export interface HoldOptions {
  questions: HoldQuestion[];
  /** An intent, not a state change: the inbox marks a question answered only when update() brings it back answered. */
  onAnswer: (q: HoldQuestion, answer: string) => void;
}
export function fmtWait(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m` : `${Math.floor(s / 3600)}h`;
}

export interface Hold {
  update(questions: HoldQuestion[]): void;
}

/** Owner-hold inbox: one durable question per item, option buttons plus free text, keyboard friendly. */
export function hold(el: HTMLElement, { questions, onAnswer }: HoldOptions): Hold {
  let state = questions;

  function item(q: HoldQuestion): HTMLElement {
    const d = document.createElement("div");
    d.className = "yh-item";
    d.dataset.id = q.id;
    const p = document.createElement("div");
    p.className = "yh-prompt";
    p.textContent = q.prompt;
    const m = document.createElement("div");
    m.className = "yh-meta";
    const icon = q.kind === "stuck" ? "⚠️ stuck" : q.kind === "gate" ? "🚧 gate" : "❓ question";
    const wait = q.since !== undefined ? ` · waiting ${fmtWait(Date.now() / 1000 - q.since)}` : "";
    m.textContent = `${icon} · ${q.run}${wait}`;
    d.dataset.kind = q.kind ?? "question";
    d.append(p, m);
    if (q.answer !== undefined) {
      const a = document.createElement("div");
      a.className = "yh-answer";
      a.textContent = `answered: ${q.answer}`;
      d.append(a);
      return d;
    }
    const row = document.createElement("div");
    row.className = "yh-row";
    for (const o of q.options) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = o;
      b.onclick = () => onAnswer(q, o);
      row.append(b);
    }
    const f = document.createElement("form");
    const i = document.createElement("input");
    i.placeholder = "other answer";
    i.setAttribute("aria-label", `answer for ${q.id}`);
    f.append(i);
    f.onsubmit = (e) => {
      e.preventDefault();
      if (i.value.trim()) onAnswer(q, i.value.trim());
    };
    row.append(f);
    d.append(row);
    return d;
  }

  function render(): void {
    el.classList.add("yh");
    if (!state.length) {
      el.textContent = "No questions waiting.";
      return;
    }
    const open = state.filter((q) => q.answer === undefined);
    const done = state.filter((q) => q.answer !== undefined);
    el.replaceChildren(...[...open, ...done].map(item));
  }

  render();
  return {
    update(n) {
      state = n;
      render();
    },
  };
}
