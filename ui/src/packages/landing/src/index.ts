export type LandState = "landing" | "queued" | "held" | "sent_back" | "landed" | "undone";
export type BackReason = "conflict" | "red" | "base_red" | "moved" | "rejected" | "refused";
export interface LandItem {
  pr: number;
  title: string;
  ticket?: string;
  /** Head sha the approval is bound to. */
  head: string;
  state: LandState;
  /** Seconds (epoch) since the item entered its state. */
  since: number;
  position?: number;
  /** Why it is held, as short phrases. */
  heldFor?: string[];
  reason?: BackReason;
  /** Free text; for a conflict, like "2 files". */
  detail?: string;
  landedSha?: string;
}
export interface LandingState {
  enabled: boolean;
  target: string;
  items: LandItem[];
}
export interface LandingOptions extends LandingState {
  /** Seconds; defaults to the wall clock. */
  now?: () => number;
  onApprove(i: LandItem): void;
  onHold(i: LandItem): void;
  onUndo(i: LandItem): void;
  onOpen(i: LandItem): void;
}
export interface Landing {
  update(state: LandingState): void;
  tick(): void;
}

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
  return `${Math.floor(s / 3600)}h`;
}

/** Short reason text. `held` rows say what to do about a moved head. */
export function reasonText(i: LandItem, held = false): string {
  switch (i.reason) {
    case "conflict": {
      const m = i.detail?.match(/(\d+)\s*files?/i);
      return m ? `conflict · ${m[1]} file${m[1] === "1" ? "" : "s"}` : "conflict";
    }
    case "red":
      return "tests red";
    case "base_red":
      return "main is red";
    case "moved":
      return held ? "head moved, approve again" : "head moved";
    case "rejected":
      return "draft/closed";
    case "refused":
      return "push refused";
    default:
      return "";
  }
}

/**
 * The landing queue: what is merging now, what waits, what needs your approval, what was sent back and what landed today.
 * Buttons only emit intents; a row changes when update() brings the new state back.
 */
export function landing(root: HTMLElement, opts: LandingOptions): Landing {
  let state: LandingState = { enabled: opts.enabled, target: opts.target, items: opts.items };
  const now = opts.now ?? (() => Date.now() / 1000);
  let landedOpen = false;
  const expanded = new Set<number>();
  const confirming = new Set<number>();
  root.classList.add("yl");

  const age = (i: LandItem) => fmtAge(now() - i.since);

  function makeRow(i: LandItem, tone: string): HTMLElement {
    const r = el("article", "yl-row");
    r.dataset.state = i.state;
    r.dataset.tone = tone;
    r.dataset.pr = String(i.pr);
    r.tabIndex = 0;
    r.onkeydown = (e) => {
      if (e.key === "Enter" && e.target === r) opts.onOpen(i);
    };
    return r;
  }
  const line = (...kids: (HTMLElement | string)[]) => {
    const l = el("div", "yl-line");
    l.append(...kids);
    return l;
  };
  const titleEl = (i: LandItem) => el("span", "yl-title", `#${i.pr} ${i.title}`);
  const btn = (label: string, cls: string, fn: () => void) => {
    const b = el("button", `yl-btn ${cls}`, label);
    b.type = "button";
    b.onclick = (e) => {
      e.stopPropagation();
      fn();
    };
    return b;
  };

  function landingRow(i: LandItem): HTMLElement {
    const r = makeRow(i, "run");
    r.onclick = () => opts.onOpen(i);
    r.append(line(titleEl(i), el("span", "yl-meta", `landing ${age(i)}`)));
    r.append(el("div", "yl-sub", [i.ticket, "landing"].filter(Boolean).join(" · ")));
    return r;
  }
  function queuedRow(i: LandItem): HTMLElement {
    const r = makeRow(i, "mut");
    r.onclick = () => opts.onOpen(i);
    r.append(line(el("span", "yl-num", i.position !== undefined ? String(i.position) : "·"), titleEl(i), el("span", "yl-meta", `waiting ${age(i)}`)));
    return r;
  }
  function heldRow(i: LandItem): HTMLElement {
    const r = makeRow(i, "warn");
    r.onclick = () => opts.onOpen(i);
    const why = [...(i.heldFor ?? [])];
    const rt = reasonText(i, true);
    if (rt) why.unshift(rt);
    r.append(
      line(
        titleEl(i),
        el("span", "yl-meta", `held ${age(i)}`),
        btn("Approve", "yl-approve", () => opts.onApprove(i)),
        btn("Keep held", "yl-keep", () => opts.onHold(i)),
      ),
      el("div", "yl-sub", why.join(" · ")),
    );
    return r;
  }
  function backRow(i: LandItem): HTMLElement {
    const r = makeRow(i, "bad");
    const open = expanded.has(i.pr);
    r.setAttribute("aria-expanded", String(open));
    r.onclick = () => {
      if (expanded.has(i.pr)) expanded.delete(i.pr);
      else expanded.add(i.pr);
      render();
    };
    r.onkeydown = (e) => {
      if (e.key === "Enter" && e.target === r) opts.onOpen(i);
    };
    r.append(line(titleEl(i), el("span", "yl-reason", reasonText(i)), el("span", "yl-meta", age(i))));
    if (open) r.append(el("div", "yl-detail", i.detail ?? "No detail."));
    return r;
  }
  function landedRow(i: LandItem): HTMLElement {
    const r = makeRow(i, "done");
    r.onclick = () => opts.onOpen(i);
    const t = titleEl(i);
    const parts: (HTMLElement | string)[] = [t];
    if (i.state === "undone") {
      t.classList.add("yl-struck");
      parts.push(el("span", "yl-meta", `undone ${age(i)}`));
    } else {
      const sha = (i.landedSha ?? "").slice(0, 7);
      parts.push(el("code", "yl-sha", sha), el("span", "yl-meta", age(i)));
      if (confirming.has(i.pr)) {
        parts.push(
          el("span", "yl-ask", `Revert ${sha}?`),
          btn("Yes", "yl-yes", () => {
            confirming.delete(i.pr);
            opts.onUndo(i);
            render();
          }),
          btn("No", "yl-no", () => {
            confirming.delete(i.pr);
            render();
          }),
        );
      } else
        parts.push(
          btn("Undo", "yl-undo", () => {
            confirming.add(i.pr);
            render();
          }),
        );
    }
    r.append(line(...parts));
    return r;
  }

  function section(title: string, cls: string, rows: HTMLElement[]): HTMLElement {
    const s = el("section", `yl-sec ${cls}`);
    s.append(el("h3", "yl-h", title), ...rows);
    return s;
  }

  function render(): void {
    const head = el("header", "yl-head");
    head.append(el("b", undefined, `LANDING → ${state.target}`));
    if (!state.enabled) {
      root.replaceChildren(head, el("p", "yl-empty", "Landing is off. Nothing merges on your behalf."));
      return;
    }
    const by = (s: LandState) => state.items.filter((i) => i.state === s);
    const landingNow = by("landing");
    const queued = by("queued").sort((a, b) => (a.position ?? 1e9) - (b.position ?? 1e9));
    const held = by("held");
    const back = by("sent_back");
    const landed = state.items.filter((i) => i.state === "landed" || i.state === "undone");

    const counts = el("div", "yl-counts");
    const add = (n: number, label: string) => {
      if (n > 0) counts.append(el("span", undefined, `${n} ${label}`));
    };
    add(landingNow.length, "landing");
    add(queued.length, "waiting");
    add(held.length, "held");
    add(back.length, "sent back");

    const parts: HTMLElement[] = [head, counts];
    if (state.items.some((i) => i.reason === "base_red")) {
      const b = el("div", "yl-banner", "main is red: nothing can land");
      b.setAttribute("role", "alert");
      parts.push(b);
    }
    if (!landingNow.length && !queued.length) parts.push(el("p", "yl-empty", "Nothing waiting to land."));
    if (landingNow.length) parts.push(section("Landing", "yl-landing", landingNow.map(landingRow)));
    if (queued.length) parts.push(section("Queue", "yl-queue", queued.map(queuedRow)));
    if (held.length) parts.push(section(`Needs your approval (${held.length})`, "yl-held", held.map(heldRow)));
    if (back.length) parts.push(section(`Sent back (${back.length})`, "yl-back", back.map(backRow)));
    if (landed.length) {
      const s = el("section", "yl-sec yl-landed");
      const h = el("button", "yl-h yl-toggle", `Landed today (${landed.length}) ${landedOpen ? "▾" : "▸"}`);
      h.type = "button";
      h.setAttribute("aria-expanded", String(landedOpen));
      h.onclick = () => {
        landedOpen = !landedOpen;
        render();
      };
      s.append(h);
      if (landedOpen) s.append(...landed.map(landedRow));
      parts.push(s);
    }
    root.replaceChildren(...parts);
  }

  render();
  return {
    update(s) {
      state = s;
      render();
    },
    tick: render,
  };
}
