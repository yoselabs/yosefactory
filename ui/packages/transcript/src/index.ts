import type { GroupStatus, ToolKind, TranscriptEvent } from "@yose/contract";

export interface TranscriptOptions { max?: number; ellipsisAt?: number; /** output lines shown per tool call before "… +N lines" */ outputLines?: number;
  /** Live-focus: when a new tool call starts, fold the previous call's output to a one-line summary. */
  focus?: boolean }
export interface Transcript {
  push(ev: TranscriptEvent): void;
  pause(v: boolean): void;
  /** "no-res" hides tool output lines. */
  filter(f: "all" | "no-res"): void;
  clear(): void;
}

export const KIND_ICON: Record<ToolKind, string> = { read: "📖", edit: "✏️", search: "🔎", test: "🧪", web: "🌐", git: "🌿", run: "⚡" };
const STATUS_ICON: Record<GroupStatus, string> = { running: "⏳", done: "✅", failed: "❌" };

/** Guess the kind of a tool line from its command or tool name. Order matters: the first match wins. */
export function inferKind(cmd: string): ToolKind {
  const c = cmd.trim().toLowerCase();
  if (/^(git|gh)\b/.test(c)) return "git";
  if (/^(rg|grep|ag|find|fd|glob|search)\b/.test(c)) return "search";
  if (/^(pytest|just check|just test|vitest|jest|npm test|pnpm test|cargo test|go test)\b/.test(c)) return "test";
  if (/^(cat|head|tail|less|read|ls|tree|sed -n)\b/.test(c)) return "read";
  if (/^(apply_patch|edit|write|patch|sed -i|mv|cp|touch|mkdir)\b/.test(c)) return "edit";
  if (/^(curl|wget|fetch|websearch|webfetch)\b/.test(c)) return "web";
  return "run";
}

/** A long path keeps its last two segments (/a/b/c/d.py -> …/c/d.py); any other long token keeps both ends. */
function shortToken(t: string, limit: number): string {
  if (t.length <= limit) return t;
  if (t.includes("/")) {
    const parts = t.split("/").filter(Boolean);
    const two = `…/${parts.slice(-2).join("/")}`;
    if (two.length <= limit) return two;
    return `…/${parts[parts.length - 1]}`.slice(-limit);
  }
  const k = Math.floor((limit - 1) / 2);
  return `${t.slice(0, k)}…${t.slice(t.length - k)}`;
}

/**
 * Shorten a command to about `max` characters keeping what carries meaning: the program first, the target (last token)
 * last, as much of the arguments between as fits, then a single `…`. Returns the input untouched when it already fits.
 */
export function smartEllipsis(cmd: string, max = 80): string {
  const text = cmd.replace(/\s+/g, " ").trim();
  if (text.length <= max) return text;
  const tokens = text.split(" ").map((t) => shortToken(t, 40));
  if (tokens.length === 1) return shortToken(text, max);
  const tail = tokens[tokens.length - 1];
  let out = tokens[0];
  let used = 1;
  const budget = max - tail.length - 4; // " … " plus the tail
  for (let i = 1; i < tokens.length - 1; i++) {
    if (out.length + 1 + tokens[i].length > budget) break;
    out += " " + tokens[i];
    used++;
  }
  const joined = used < tokens.length - 1 ? `${out} … ${tail}` : `${out} ${tail}`;
  return joined.length > max ? `${joined.slice(0, max - 1)}…` : joined;
}

const CLS = { user: "u", assistant: "a", tool: "tool", result: "res", error: "err", system: "sys", subagent: "sub" } as const;
const PRE = { user: "› ", assistant: "", tool: "", result: "", error: "❌ ", system: "· ", subagent: "" } as const;

interface Group { root: HTMLElement; head: HTMLElement; body: HTMLElement; title: string }

/**
 * Framework-free rolling transcript for structured agent events: bounded (max top-level rows), pinned to the bottom
 * unless the reader scrolls up, batched per animation frame. Tool lines carry an emoji for the action and a smart
 * ellipsis for long commands (the ⋯ button shows the full text); clicking a tool line folds its output. Subagent
 * events draw a collapsed nested group with status and cost. Raw PTY output is out of scope: use xterm.js for that.
 */
export function transcript(el: HTMLElement, { max = 500, ellipsisAt = 80, outputLines = 5, focus = false }: TranscriptOptions = {}): Transcript {
  let paused = false;
  let pinned = true;
  let hideRes = false;
  const buf: TranscriptEvent[] = [];
  const groups = new Map<string, Group>();
  el.classList.add("yt");
  el.addEventListener("scroll", () => { pinned = el.scrollTop + el.clientHeight >= el.scrollHeight - 8; });

  /** Fold or unfold the output that follows a tool line; a folded call keeps a "· N lines" summary. */
  function fold(s: HTMLElement, hide: boolean): void {
    s.dataset.folded = hide ? "1" : "0";
    let count = 0;
    let n = s.nextElementSibling as HTMLElement | null;
    while (n && (n.classList.contains("yt-res") || n.classList.contains("yt-moreln"))) {
      if (n.classList.contains("yt-res")) count++;
      n.hidden = hide || (n.classList.contains("yt-extra") && !extraOpen(n));
      n = n.nextElementSibling as HTMLElement | null;
    }
    s.querySelector(".yt-sum")?.remove();
    if (hide && count) {
      const m = document.createElement("span");
      m.className = "yt-sum";
      m.textContent = ` · ${count} ${count === 1 ? "line" : "lines"}`;
      s.append(m);
    }
  }

  let lastTool: HTMLElement | null = null;

  function toolLine(ev: TranscriptEvent): HTMLElement {
    const s = document.createElement("span");
    s.className = "yt-ln yt-tool";
    const full = ev.text;
    const short = smartEllipsis(full, ellipsisAt);
    const icon = document.createElement("span");
    icon.className = "yt-icon";
    icon.textContent = KIND_ICON[ev.kind ?? inferKind(full)] + " ";
    const label = document.createElement("span");
    label.className = "yt-cmd";
    label.textContent = short;
    label.title = full;
    s.append(icon, label);
    if (short !== full.replace(/\s+/g, " ").trim()) {
      const more = document.createElement("button");
      more.type = "button";
      more.className = "yt-more";
      more.textContent = "⋯";
      more.setAttribute("aria-label", "show full command");
      more.onclick = (e) => {
        e.stopPropagation();
        const open = label.dataset.full === "1";
        label.textContent = open ? short : full;
        label.dataset.full = open ? "0" : "1";
      };
      s.append(more);
    }
    if (ev.ok !== undefined || ev.ms !== undefined) {
      const r = document.createElement("span");
      r.className = "yt-end";
      r.dataset.ok = String(ev.ok !== false);
      r.textContent = ` ${ev.ok === false ? "✗" : "✓"}${ev.ms !== undefined ? ` ${ev.ms >= 1000 ? `${(ev.ms / 1000).toFixed(ev.ms >= 10000 ? 0 : 1)}s` : `${ev.ms}ms`}` : ""}`;
      s.append(r);
    }
    s.onclick = () => fold(s, s.dataset.folded !== "1");
    return s;
  }

  /** An extra output line (past the cap) shows only when the "… +N lines" marker before it is open. */
  function extraOpen(n: HTMLElement): boolean {
    let m = n.previousElementSibling as HTMLElement | null;
    while (m && !m.classList.contains("yt-moreln")) m = m.previousElementSibling as HTMLElement | null;
    return m?.dataset.open === "1";
  }

  /** Per container: how many output lines the current tool call has produced, and its marker. */
  const runs = new WeakMap<HTMLElement, { n: number; marker?: HTMLElement; extra: number }>();

  function placeResult(s: HTMLElement, container: HTMLElement): void {
    let r = runs.get(container);
    if (!r) { r = { n: 0, extra: 0 }; runs.set(container, r); }
    r.n++;
    if (r.n <= outputLines) { container.append(s); return; }
    r.extra++;
    s.classList.add("yt-extra");
    if (!r.marker) {
      const m = document.createElement("button");
      m.type = "button";
      m.className = "yt-ln yt-moreln";
      m.dataset.open = "0";
      const mk = m;
      m.onclick = () => {
        mk.dataset.open = mk.dataset.open === "1" ? "0" : "1";
        let n = mk.nextElementSibling as HTMLElement | null;
        while (n?.classList.contains("yt-extra")) { n.hidden = mk.dataset.open !== "1"; n = n.nextElementSibling as HTMLElement | null; }
        label();
      };
      const label = () => { mk.textContent = mk.dataset.open === "1" ? "▾ show less" : `… +${r!.extra} ${r!.extra === 1 ? "line" : "lines"}`; };
      (m as HTMLElement & { relabel?: () => void }).relabel = label;
      r.marker = m;
      container.append(m);
    }
    (r.marker as HTMLElement & { relabel?: () => void }).relabel!();
    r.marker.hidden = hideRes;
    s.hidden = true;
    container.append(s);
  }

  function line(ev: TranscriptEvent): HTMLElement {
    if (ev.type === "tool") return toolLine(ev);
    const s = document.createElement("span");
    s.className = `yt-ln yt-${CLS[ev.type]}`;
    s.textContent = PRE[ev.type] + ev.text;
    if (ev.type === "result") s.hidden = hideRes;
    return s;
  }

  function group(ev: TranscriptEvent): void {
    const id = ev.id ?? ev.text;
    let g = groups.get(id);
    if (!g) {
      const root = document.createElement("div");
      root.className = "yt-group";
      const head = document.createElement("button");
      head.type = "button";
      head.className = "yt-ghead";
      const body = document.createElement("div");
      body.className = "yt-gbody";
      body.hidden = true;
      head.onclick = () => { body.hidden = !body.hidden; root.dataset.open = body.hidden ? "0" : "1"; };
      root.append(head, body);
      g = { root, head, body, title: ev.text };
      groups.set(id, g);
      el.append(root);
    }
    const cost = ev.cost === undefined ? "" : ev.cost === null ? " · $?" : ` · $${ev.cost.toFixed(2)}`;
    g.head.textContent = `🤖 ${g.title} ${STATUS_ICON[ev.status ?? "running"]}${cost}`;
    g.root.dataset.status = ev.status ?? "running";
  }

  function flush(): void {
    const top = document.createDocumentFragment();
    for (const e of buf.splice(0)) {
      if (e.type === "subagent") { el.append(top); group(e); continue; }
      const target = e.parent ? groups.get(e.parent)?.body : undefined;
      const dest = target ?? el;
      if (e.type === "result") {
        // results are placed straight into the live container so the cap and marker see them in order
        if (!target) el.append(top);
        placeResult(line(e), dest);
        continue;
      }
      if (e.type === "tool") {
        runs.delete(dest);
        if (focus && lastTool && el.contains(lastTool) && lastTool.dataset.folded !== "1") { el.append(top); fold(lastTool, true); }
        const tl = line(e);
        lastTool = tl;
        (target ?? top).append(tl);
        continue;
      }
      (target ?? top).append(line(e));
    }
    el.append(top);
    while (el.childElementCount > max) {
      const first = el.firstElementChild!;
      for (const [k, g] of groups) if (g.root === first) groups.delete(k);
      first.remove();
    }
    if (pinned) el.scrollTop = el.scrollHeight;
  }

  return {
    push(ev) { buf.push(ev); if (!paused) requestAnimationFrame(flush); },
    pause(v) { paused = v; if (!v) flush(); },
    filter(f) {
      hideRes = f === "no-res";
      el.querySelectorAll<HTMLElement>(".yt-res").forEach((n) => (n.hidden = hideRes || (n.classList.contains("yt-extra") && !extraOpen(n))));
      el.querySelectorAll<HTMLElement>(".yt-moreln").forEach((n) => (n.hidden = hideRes));
    },
    clear() { el.replaceChildren(); buf.length = 0; groups.clear(); },
  };
}
