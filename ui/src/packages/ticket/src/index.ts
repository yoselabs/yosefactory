import { type Ticket, ticketProgress } from "@yose/contract";

export interface TicketView {
  update(t: Ticket): void;
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

/**
 * The work view of a ticket: the first thing anyone clicking a card wants to know. What are we doing (the title and
 * description), how will we know it is done (the acceptance list with progress), what blocks it, where to read more.
 * Read-only: the tracker owns the ticket. Link URLs are only drawn when they are http(s).
 */
export function ticket(root: HTMLElement, initial: Ticket): TicketView {
  function render(t: Ticket): void {
    root.classList.add("yk");
    const head = el("div", "yk-head");
    head.append(el("span", "yk-id", t.id), el("span", "yk-status", t.status));
    for (const l of t.labels ?? []) head.append(el("span", "yk-label", l));
    const title = el("h3", "yk-title", t.title);
    const desc = el("p", "yk-desc", t.description);
    const parts: HTMLElement[] = [head, title, desc];

    if (t.blockedBy?.length) parts.push(el("div", "yk-blocked", `Blocked by ${t.blockedBy.join(", ")}`));

    const p = ticketProgress(t);
    if (p.total) {
      const h = el("h4", "yk-sub", `Done when (${p.done} of ${p.total})`);
      const bar = el("i", "yk-bar");
      const fill = el("b");
      fill.style.width = `${Math.round((p.done / p.total) * 100)}%`;
      bar.append(fill);
      const ul = el("ul", "yk-acc");
      for (const a of t.acceptance) {
        const li = el("li", undefined, `${a.done ? "☑" : "☐"} ${a.text}`);
        li.dataset.done = String(a.done);
        ul.append(li);
      }
      parts.push(h, bar, ul);
    }
    const links = (t.links ?? []).filter((l) => /^https?:\/\//.test(l.url));
    if (links.length) {
      const ul = el("ul", "yk-links");
      for (const l of links) {
        const a = el("a", undefined, l.title);
        a.href = l.url;
        a.target = "_blank";
        a.rel = "noreferrer noopener";
        const li = el("li");
        li.append(a);
        ul.append(li);
      }
      parts.push(el("h4", "yk-sub", "Links"), ul);
    }
    root.replaceChildren(...parts);
  }
  render(initial);
  return { update: render };
}
