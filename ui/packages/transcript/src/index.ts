import type { GroupStatus, ToolKind, TranscriptEvent } from "@yose/contract";

export interface TranscriptOptions { max?: number; ellipsisAt?: number }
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
export function transcript(el: HTMLElement, { max = 500, ellipsisAt = 80 }: TranscriptOptions = {}): Transcript {
  let paused = false;
  let pinned = true;
  let hideRes = false;
  const buf: TranscriptEvent[] = [];
  const groups = new Map<string, Group>();
  el.classList.add("yt");
  el.addEventListener("scroll", () => { pinned = el.scrollTop + el.clientHeight >= el.scrollHeight - 8; });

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
    s.onclick = () => {
      let n = s.nextElementSibling;
      while (n?.classList.contains("yt-res")) {
        (n as HTMLElement).hidden = !(n as HTMLElement).hidden;
        n = n.nextElementSibling;
      }
    };
    return s;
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
    filter(f) { hideRes = f === "no-res"; el.querySelectorAll<HTMLElement>(".yt-res").forEach((n) => (n.hidden = hideRes)); },
    clear() { el.replaceChildren(); buf.length = 0; groups.clear(); },
  };
}
