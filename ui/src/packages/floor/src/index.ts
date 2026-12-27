import { type FloorSlot, floorCounts, type SlotState, waitText, waitTone } from "@yose/contract";

export interface FloorOptions {
  slots: FloorSlot[];
  /** Tickets waiting for a slot, in order. They are not bound to any slot. */
  queue?: { id: string; title: string }[];
  /** Seconds; defaults to the wall clock. A function so a test or a replay can drive it. */
  now?: () => number;
  onSelect?: (ticketId: string) => void;
}
export interface Floor {
  update(slots: FloorSlot[], queue?: { id: string; title: string }[]): void;
  tick(): void;
}

const PILL: Record<SlotState, string> = {
  starting: "starting",
  running: "running",
  stuck: "stuck",
  look: "your look",
  free: "free",
  idle: "idle",
  held: "waiting on you",
  waiting: "waiting",
};

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

export function fmtAge(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

/**
 * The floor: one row per slot, saying what each is doing, plus a strip of tickets waiting for a slot. Modelled on the
 * task-loop dashboard's slot card: a state pill, the current ticket, what it is doing and for how long, and for a
 * free or waiting slot, the reason. A stuck slot reads "stuck 4m" and never uses a pause sign (that reads as fine).
 * The counts line on top answers "is anything wrong" before any row is read.
 */
export function floor(root: HTMLElement, opts: FloorOptions): Floor {
  let slots = opts.slots;
  let queue = opts.queue ?? [];
  const now = opts.now ?? (() => Date.now() / 1000);
  root.classList.add("yf");

  function pill(s: FloorSlot): string {
    if (s.state === "stuck") return `stuck${s.since !== undefined ? ` ${fmtAge(now() - s.since)}` : ""}`;
    return PILL[s.state];
  }

  function row(s: FloorSlot): HTMLElement {
    const art = el("article", "yf-slot");
    art.dataset.state = s.state;
    if (s.state === "waiting" && s.wait) art.dataset.tone = waitTone(s.wait, now());
    const head = el("div", "yf-head");
    head.append(el("b", undefined, s.name), el("span", "yf-lane", s.lane), el("span", "yf-pill", pill(s)));
    if (s.problems) head.append(el("span", "yf-warn", `⚠ ${s.problems}`));
    art.append(head);
    if (s.ticket) {
      const t = el("div", "yf-title", s.ticket.title);
      const bits = [s.ticket.id];
      if (s.state === "starting") bits.push(`starting${s.since !== undefined ? ` ${fmtAge(now() - s.since)}` : ""}${s.startup ? ` · ${s.startup}` : ""}`);
      else if (s.state === "waiting") bits.push(s.wait ? waitText(s.wait, now()) : (s.doing ?? "Waiting"));
      else if (s.doing) bits.push(`${s.doing}${s.since !== undefined && s.state !== "held" ? ` · ${fmtAge(now() - s.since)}` : ""}`);
      if (s.state === "held" && s.idleWhy) bits.push(s.idleWhy);
      art.append(t, el("div", "yf-sub", bits.join(" · ")));
      art.tabIndex = 0;
      const open = () => opts.onSelect?.(s.ticket!.id);
      art.onclick = open;
      art.onkeydown = (e) => {
        if (e.key === "Enter") open();
      };
    } else {
      art.append(el("div", "yf-title", s.state === "free" ? "Free" : "Idle"), el("div", "yf-sub", s.idleWhy ?? ""));
    }
    return art;
  }

  function render(): void {
    const c = floorCounts(slots);
    const counts = el("div", "yf-counts");
    const add = (cls: string, n: number, label: string, always = false) => {
      if (n > 0 || always) {
        const sp = el("span", undefined, `${n} ${label}`);
        sp.dataset.tone = cls;
        counts.append(sp);
      }
    };
    add("run", c.running, "running", true);
    add("wait", c.waiting, "waiting");
    add("bad", c.stuck, "stuck");
    add("you", c.look, "your look");
    add("mut", c.free, "free", true);
    const parts: HTMLElement[] = [counts, ...slots.map(row)];
    if (queue.length) {
      const q = el("div", "yf-queue");
      q.append(el("b", undefined, `Up next (${queue.length})`));
      for (const t of queue) {
        const b = el("button", "yf-q", `${t.id} · ${t.title}`);
        b.type = "button";
        b.onclick = () => opts.onSelect?.(t.id);
        q.append(b);
      }
      parts.push(q);
    }
    root.replaceChildren(...parts);
  }

  render();
  return {
    update(s, q) {
      slots = s;
      if (q) queue = q;
      render();
    },
    tick: render,
  };
}
