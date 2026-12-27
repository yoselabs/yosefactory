import type { GroupStatus, ToolKind, TranscriptEvent } from "@yose/contract";

export interface TranscriptOptions {
  max?: number;
  ellipsisAt?: number;
  /** Output lines kept visible at the top of a call, and at the bottom (the tail follows the live output). */
  head?: number;
  tail?: number;
  /** A call at least this slow (ms) is drawn as heavy. */
  heavyMs?: number;
  /** Live-focus: when a new tool call starts, fold the previous call's output to a one-line summary. */
  focus?: boolean;
  /** Unix seconds of the owner's last look: a divider "— new since 14:02 · 12 steps, 1 failed —" goes before the first newer event. */
  newSince?: number;
}
export interface Transcript {
  push(ev: TranscriptEvent): void;
  pause(v: boolean): void;
  /** "no-res" hides tool output lines. */
  filter(f: "all" | "no-res"): void;
  /** Show only the lines of one stage (a node id); null shows all. */
  only(node: string | null): void;
  /** Scroll the "new since" divider into view, if there is one. */
  showNew(): void;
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
  const tail = tokens[tokens.length - 1] ?? "";
  let out = tokens[0] ?? "";
  let used = 1;
  const budget = max - tail.length - 4; // " … " plus the tail
  for (let i = 1; i < tokens.length - 1; i++) {
    const tok = tokens[i] ?? "";
    if (out.length + 1 + tok.length > budget) break;
    out += ` ${tok}`;
    used++;
  }
  const joined = used < tokens.length - 1 ? `${out} … ${tail}` : `${out} ${tail}`;
  return joined.length > max ? `${joined.slice(0, max - 1)}…` : joined;
}

/** Five characters at most, no spaces: 320ms, 7.0s, 42s, 1m35s, 2h05m. */
export function fmtMsShort(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const s = ms / 1000;
  if (s < 10) return `${s.toFixed(1)}s`;
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m${String(Math.round(s % 60)).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}m`;
}

export function fmtMs(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const s = ms / 1000;
  if (s < 10) return `${s.toFixed(1)}s`;
  if (s < 60) return `${Math.round(s)}s`;
  return `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, "0")}s`;
}

/** 480 -> "480", 1204 -> "1.2k", 12400 -> "12k", 1.2e6 -> "1.2M". */
export function fmtTok(n: number): string {
  if (n < 1000) return String(n);
  if (n < 1e4) return `${(n / 1e3).toFixed(1)}k`;
  if (n < 1e6) return `${Math.round(n / 1e3)}k`;
  return `${(n / 1e6).toFixed(1)}M`;
}

const CLS = { user: "u", assistant: "a", tool: "tool", result: "res", error: "err", system: "sys", subagent: "sub" } as const;
const PRE = { user: "👤 ", assistant: "", tool: "", result: "", error: "❌ ", system: "· ", subagent: "" } as const;

interface Group {
  root: HTMLElement;
  head: HTMLElement;
  body: HTMLElement;
  title: string;
}
/** The output of one tool call: its lines, which of them the cap hides, and the marker that opens them. */
interface Run {
  tool: HTMLElement | null;
  lines: HTMLElement[];
  marker?: HTMLElement;
  open: boolean;
}

/**
 * Framework-free rolling transcript for structured agent events: bounded (max top-level rows), pinned to the bottom
 * unless the reader scrolls up, batched per animation frame. A tool line carries an emoji for the action, a smart
 * ellipsis for long commands, and how long it took (heavy calls stand out; ⓘ opens time, tokens and the full command).
 * Output keeps its first `head` lines and its last `tail` lines, so a live call always shows what it is doing now, with
 * "… +N lines" between. Clicking a tool line folds its output. Subagent events draw a collapsed nested group with status
 * and cost. A tool event with an `id` seen before updates that line (how a running call gets its end time).
 * Raw PTY output is out of scope: use xterm.js for that.
 */
export function transcript(
  el: HTMLElement,
  { max = 500, ellipsisAt = 80, head = 1, tail = 4, heavyMs = 30_000, focus = false, newSince }: TranscriptOptions = {},
): Transcript {
  let paused = false;
  let pinned = true;
  let hideRes = false;
  const buf: TranscriptEvent[] = [];
  const groups = new Map<string, Group>();
  const toolsById = new Map<string, HTMLElement>();
  const runOfTool = new WeakMap<HTMLElement, Run>();
  const current = new WeakMap<HTMLElement, Run>(); // container -> the run receiving output now
  let lastTool: HTMLElement | null = null;
  let curNode: string | undefined;
  let onlyNode: string | null = null;
  let divider: HTMLElement | null = null;
  let dSteps = 0;
  let dFailed = 0;
  /** Which stage a line belongs to: its own node, or the latest node seen before it. */
  function tag(s: HTMLElement, ev: TranscriptEvent): void {
    if (ev.node !== undefined) curNode = ev.node;
    if (curNode === undefined) return;
    s.dataset.node = curNode;
    if (onlyNode !== null && curNode !== onlyNode) s.classList.add("yt-off");
  }
  function dividerText(): string {
    const at = new Date((newSince ?? 0) * 1000);
    const hm = `${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(2, "0")}`;
    return `— new since ${hm}${dSteps ? ` · ${dSteps} ${dSteps === 1 ? "step" : "steps"}${dFailed ? `, ${dFailed} failed` : ""}` : ""} —`;
  }
  let lastEnd: number | null = null; // seconds: when the latest finished call ended, for the latency of the next one
  el.classList.add("yt");
  const hdr = document.createElement("div");
  hdr.className = "yt-hdr";
  for (const [g = "", t = ""] of [
    ["", ""],
    ["", ""],
    ["wait", "the model's wait before this call started"],
    ["time", "time the call took"],
    ["tokens", "tokens the model spent on the turn (paid input + output); the green line under the number is the cached share of input"],
    ["cost", "cost of the call, shown from one cent"],
    ["", ""],
  ]) {
    const c = document.createElement("span");
    c.textContent = g;
    c.title = t;
    hdr.append(c);
  }
  el.append(hdr);
  // Following: the view sticks to the newest line. Scrolling up stops it and shows "↓ N new" to jump back.
  const jump = document.createElement("button");
  jump.type = "button";
  jump.className = "yt-jump";
  jump.hidden = true;
  let unseen = 0;
  jump.onclick = () => {
    pinned = true;
    unseen = 0;
    jump.hidden = true;
    el.scrollTop = el.scrollHeight;
  };
  el.addEventListener("scroll", () => {
    pinned = el.scrollTop + el.clientHeight >= el.scrollHeight - 8;
    if (pinned) {
      unseen = 0;
      jump.hidden = true;
    }
  });

  /** Decide what of a run shows: nothing when the call is folded or output is hidden, else head, tail, or all when open. */
  function apply(r: Run): void {
    const folded = r.tool?.dataset.folded === "1";
    const n = r.lines.length;
    const capped = r.open || n <= head + tail ? 0 : n - head - tail;
    r.lines.forEach((l, i) => {
      const mid = capped > 0 && i >= head && i < n - tail;
      l.hidden = hideRes || folded || mid;
    });
    if (r.marker) {
      r.marker.hidden = hideRes || folded || (capped === 0 && !r.open);
      r.marker.textContent = r.open ? "▾ show less" : `… +${capped} ${capped === 1 ? "line" : "lines"}`;
    }
    const sum = r.tool?.querySelector(".yt-sum");
    sum?.remove();
    if (folded && n && r.tool) {
      const m = document.createElement("span");
      m.className = "yt-sum";
      m.textContent = ` · ${n} ${n === 1 ? "line" : "lines"}`;
      r.tool.append(m);
    }
  }

  function endBadge(s: HTMLElement, ev: TranscriptEvent): void {
    if (ev.ok === undefined && ev.ms === undefined) return;
    s.querySelector(".yt-end")?.remove();
    s.querySelector(".yt-live")?.remove();
    s.classList.remove("yt-running");
    const r = document.createElement("button");
    r.type = "button";
    r.className = "yt-end";
    r.dataset.ok = String(ev.ok !== false);
    if (ev.ms !== undefined && ev.ms >= heavyMs) {
      r.dataset.heavy = "1";
      s.classList.add("yt-heavy");
    }
    const ms = document.createElement("span");
    ms.className = "yt-ms";
    ms.textContent = ev.ms !== undefined ? fmtMsShort(ev.ms) : "";
    if (ev.ms !== undefined) s.dataset.dur = String(ev.ms);
    if (ev.ts !== undefined) lastEnd = ev.ts;
    const usd = document.createElement("span");
    usd.className = "yt-usd";
    usd.textContent = typeof ev.cost === "number" && ev.cost >= 0.01 ? `$${ev.cost.toFixed(2)}` : ""; // blank below a cent: no "0.00" noise
    const ok = document.createElement("span");
    ok.className = "yt-ok";
    ok.textContent = ev.ok === false ? "❌" : "✅";
    r.append(ms, usd, ok);
    r.title = "details";
    r.setAttribute("aria-label", "show details of this command");
    r.onclick = (e) => {
      e.stopPropagation();
      const d = s.querySelector<HTMLElement>(".yt-detail");
      if (d) d.hidden = !d.hidden;
    };
    s.querySelector(".yt-more")?.before(r) ?? s.append(r);
    s.querySelector(".yt-detail")?.remove();
    const d = document.createElement("span");
    d.className = "yt-detail";
    d.hidden = true;
    const rows: string[] = [];
    if (ev.ms !== undefined) rows.push(`took ${fmtMs(ev.ms)}`);
    if (ev.tokens !== undefined) rows.push(`${ev.tokens.toLocaleString("en-US")} tokens`);
    if (ev.cost !== undefined && ev.cost !== null) rows.push(`$${ev.cost.toFixed(2)}`);
    if (ev.exit !== undefined) rows.push(`exit ${ev.exit}`);
    d.textContent = `${rows.join(" · ")}\n${ev.text}`;
    s.append(d);
  }

  function setTok(s: HTMLElement, t: NonNullable<TranscriptEvent["tok"]>): void {
    const c = s.querySelector<HTMLElement>(".yt-tok");
    if (!c) return;
    c.textContent = t.in === null && t.out === null ? "" : fmtTok((t.in ?? 0) + (t.out ?? 0)); // one number; the split is in the tooltip
    const all = (t.in ?? 0) + (t.cached ?? 0);
    c.title = `paid input ${t.in ?? "?"} · cached ${t.cached ?? "?"} · output ${t.out ?? "?"}`;
    c.style.setProperty("--cache", all > 0 && t.cached !== null ? `${Math.round((t.cached / all) * 100)}%` : "0%");
    s.dataset.in = String((t.in ?? 0) + (t.out ?? 0));
    rank();
  }

  /** Heat by rank, not by threshold alone: at most the worst three per column are bold, the single worst is tinted. */
  function rank(): void {
    const cols: [string, string, number][] = [
      ["lat", ".yt-lat", 5000],
      ["dur", ".yt-ms", 10_000],
      ["in", ".yt-tok", 20_000],
    ];
    const tools = [...el.querySelectorAll<HTMLElement>(".yt-tool")];
    for (const [key, sel, floor] of cols) {
      const withVal = tools.map((t) => ({ t, v: Number(t.dataset[key] ?? NaN) })).filter((x) => Number.isFinite(x.v));
      for (const t of tools) t.querySelector(sel)?.classList.remove("yt-top", "yt-worst");
      withVal.sort((a, b) => b.v - a.v);
      withVal.slice(0, 3).forEach((x, i) => {
        if (x.v < floor) return;
        const c = x.t.querySelector(sel);
        c?.classList.add("yt-top");
        if (i === 0) c?.classList.add("yt-worst");
      });
    }
  }

  function toolLine(ev: TranscriptEvent): HTMLElement {
    const s = document.createElement("span");
    s.className = "yt-ln yt-tool";
    tag(s, ev);
    const full = ev.text;
    const short = smartEllipsis(full, ellipsisAt);
    const icon = document.createElement("span");
    icon.className = "yt-icon";
    icon.textContent = `${KIND_ICON[ev.kind ?? inferKind(full)]} `;
    const label = document.createElement("span");
    label.className = "yt-cmd";
    label.textContent = short;
    label.title = full;
    s.append(icon, label);
    const finishedOnly = ev.ok !== undefined && ev.ms !== undefined; // a call that arrives already finished: ts is its end
    const start = ev.ts === undefined ? undefined : finishedOnly ? ev.ts - (ev.ms ?? 0) / 1000 : ev.ts;
    const lat = document.createElement("span");
    lat.className = "yt-lat";
    if (start !== undefined && lastEnd !== null) {
      const gap = Math.max(0, start - lastEnd) * 1000;
      s.dataset.lat = String(gap);
      lat.textContent = gap >= 1000 ? fmtMsShort(gap) : "";
    }
    const tok = document.createElement("span");
    tok.className = "yt-tok";
    s.append(lat, tok);
    if (ev.tok) setTok(s, ev.tok);
    if (ev.id && ev.ok === undefined && ev.ms === undefined) {
      // only a call that will report its end can be "running"
      const run = document.createElement("span");
      run.className = "yt-live";
      run.textContent = "⏳";
      s.append(run);
      s.classList.add("yt-running");
    }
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
    endBadge(s, ev);
    s.onclick = () => {
      s.dataset.folded = s.dataset.folded === "1" ? "0" : "1";
      const r = runOfTool.get(s);
      if (r) apply(r);
    };
    return s;
  }

  function line(ev: TranscriptEvent): HTMLElement {
    const s = document.createElement("span");
    s.className = `yt-ln yt-${CLS[ev.type]}`;
    tag(s, ev);
    s.textContent = PRE[ev.type] + ev.text;
    return s;
  }

  function placeResult(s: HTMLElement, container: HTMLElement): void {
    let r = current.get(container);
    if (!r) {
      r = { tool: null, lines: [], open: false };
      current.set(container, r);
    }
    r.lines.push(s);
    const needMarker = r.lines.length > head + tail && !r.marker;
    if (needMarker) {
      const m = document.createElement("button");
      m.type = "button";
      m.className = "yt-ln yt-moreln";
      const run = r;
      m.onclick = () => {
        run.open = !run.open;
        apply(run);
      };
      r.marker = m;
    }
    container.append(s);
    if (r.marker && !r.marker.isConnected && !container.contains(r.marker)) r.lines[head]?.before(r.marker);
    apply(r);
  }

  function group(ev: TranscriptEvent): void {
    const id = ev.id ?? ev.text;
    let g = groups.get(id);
    if (!g) {
      const root = document.createElement("div");
      root.className = "yt-group";
      const h = document.createElement("button");
      h.type = "button";
      h.className = "yt-ghead";
      const body = document.createElement("div");
      body.className = "yt-gbody";
      body.hidden = true;
      h.onclick = () => {
        body.hidden = !body.hidden;
        root.dataset.open = body.hidden ? "0" : "1";
      };
      root.append(h, body);
      g = { root, head: h, body, title: ev.text };
      groups.set(id, g);
      el.append(root);
    }
    const cost = ev.cost === undefined ? "" : ev.cost === null ? " · $?" : ` · $${ev.cost.toFixed(2)}`;
    g.head.textContent = `🤖 ${g.title} ${STATUS_ICON[ev.status ?? "running"]}${cost}`;
    g.root.dataset.status = ev.status ?? "running";
  }

  function flush(): void {
    const top = document.createDocumentFragment();
    const batch = buf.splice(0);
    const added = batch.filter((e) => !(e.type === "tool" && e.id && toolsById.has(e.id))).length;
    for (const e of batch) {
      const isUpdate = e.type === "tool" && e.id !== undefined && toolsById.has(e.id);
      if (newSince !== undefined && !isUpdate && e.ts !== undefined && e.ts > newSince && e.type !== "result" && !e.parent) {
        if (!divider) {
          divider = document.createElement("div");
          divider.className = "yt-new";
          top.append(divider);
        }
        if (e.type === "tool") dSteps++;
        if (e.type === "error" || (e.type === "tool" && e.ok === false)) dFailed++;
        divider.textContent = dividerText();
      } else if (divider && isUpdate && e.ok === false) {
        dFailed++;
        divider.textContent = dividerText();
      }
      if (e.type === "subagent") {
        el.append(top);
        group(e);
        continue;
      }
      const target = e.parent ? groups.get(e.parent)?.body : undefined;
      const dest = target ?? el;
      if (e.type === "result") {
        // results go straight into the live container so the head/tail cap sees them in order
        if (!target) el.append(top);
        const s = line(e);
        s.classList.add("yt-res");
        placeResult(s, dest);
        continue;
      }
      if (e.type === "tool") {
        const known = e.id ? toolsById.get(e.id) : undefined;
        if (known) {
          if (e.tok) setTok(known, e.tok);
          endBadge(known, e);
          rank();
          const r = runOfTool.get(known);
          if (r) apply(r);
          continue;
        } // the end of a running call
        if (focus && lastTool && el.contains(lastTool) && lastTool.dataset.folded !== "1") {
          el.append(top);
          lastTool.dataset.folded = "1";
          const r = runOfTool.get(lastTool);
          if (r) apply(r);
        }
        const tl = toolLine(e);
        const run: Run = { tool: tl, lines: [], open: false };
        runOfTool.set(tl, run);
        current.set(dest, run);
        if (e.id) toolsById.set(e.id, tl);
        lastTool = tl;
        (target ?? top).append(tl);
        continue;
      }
      (target ?? top).append(line(e));
    }
    el.append(top);
    while (el.childElementCount - 1 - (jump.parentElement === el ? 1 : 0) > max) {
      const first = hdr.nextElementSibling!;
      for (const [k, g] of groups) if (g.root === first) groups.delete(k);
      first.remove();
    }
    rank();
    el.append(jump); // always last, sticky at the bottom edge
    if (pinned) el.scrollTop = el.scrollHeight;
    else if (added > 0) {
      unseen += added;
      jump.hidden = false;
      jump.textContent = `↓ ${unseen} new`;
    }
  }

  return {
    push(ev) {
      buf.push(ev);
      if (!paused) requestAnimationFrame(flush);
    },
    pause(v) {
      paused = v;
      if (!v) flush();
    },
    filter(f) {
      hideRes = f === "no-res";
      el.querySelectorAll<HTMLElement>(".yt-tool").forEach((t) => {
        const r = runOfTool.get(t);
        if (r) apply(r);
      });
    },
    only(node) {
      onlyNode = node;
      for (const n of el.querySelectorAll<HTMLElement>("[data-node]")) n.classList.toggle("yt-off", node !== null && n.dataset.node !== node);
    },
    showNew() {
      divider?.scrollIntoView?.({ block: "center" });
    },
    clear() {
      divider = null;
      dSteps = 0;
      dFailed = 0;
      el.replaceChildren(hdr);
      lastEnd = null;
      buf.length = 0;
      groups.clear();
      toolsById.clear();
      lastTool = null;
    },
  };
}
