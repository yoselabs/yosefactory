import type { TranscriptEvent } from "@yose/contract";

export interface TranscriptOptions { max?: number }
export interface Transcript {
  push(ev: TranscriptEvent): void;
  pause(v: boolean): void;
  /** "no-res" hides tool output lines. */
  filter(f: "all" | "no-res"): void;
  clear(): void;
}

const CLS = { user: "u", assistant: "a", tool: "tool", result: "res", error: "err", system: "sys" } as const;
const PRE = { user: "> ", assistant: "", tool: "$ ", result: "", error: "! ", system: "· " } as const;

/**
 * Framework-free rolling transcript for structured agent events: bounded (max lines), pinned to the bottom unless the
 * reader scrolls up, batched per animation frame, tool output collapsible by clicking its tool line.
 * Raw PTY output (ANSI, cursor control) is out of scope: use xterm.js for an interactive shell.
 */
export function transcript(el: HTMLElement, { max = 500 }: TranscriptOptions = {}): Transcript {
  let paused = false;
  let pinned = true;
  let hideRes = false;
  const buf: TranscriptEvent[] = [];
  el.classList.add("yt");
  el.addEventListener("scroll", () => { pinned = el.scrollTop + el.clientHeight >= el.scrollHeight - 8; });

  function line(ev: TranscriptEvent): HTMLElement {
    const s = document.createElement("span");
    s.className = `yt-ln yt-${CLS[ev.type]}`;
    s.textContent = PRE[ev.type] + ev.text;
    if (ev.type === "result") s.hidden = hideRes;
    if (ev.type === "tool") {
      s.onclick = () => {
        let n = s.nextElementSibling;
        while (n?.classList.contains("yt-res")) { (n as HTMLElement).hidden = !(n as HTMLElement).hidden; n = n.nextElementSibling; }
      };
    }
    return s;
  }
  function flush(): void {
    const f = document.createDocumentFragment();
    for (const e of buf.splice(0)) f.append(line(e));
    el.append(f);
    while (el.childElementCount > max) el.firstElementChild!.remove();
    if (pinned) el.scrollTop = el.scrollHeight;
  }
  return {
    push(ev) { buf.push(ev); if (!paused) requestAnimationFrame(flush); },
    pause(v) { paused = v; if (!v) flush(); },
    filter(f) { hideRes = f === "no-res"; el.querySelectorAll<HTMLElement>(".yt-res").forEach((n) => (n.hidden = hideRes)); },
    clear() { el.replaceChildren(); buf.length = 0; },
  };
}
