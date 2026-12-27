import type { Lane, RunCard } from "@yose/contract";

export interface LaneDef { id: Lane; title: string; color: string }
export interface BoardOptions {
  lanes: LaneDef[];
  cards: RunCard[];
  /** Called after a card moved by drag or arrow keys. The board never mutates the source of truth: the owner confirms via update(). */
  onMove?: (card: RunCard, from: Lane, to: Lane) => void;
  onSelect?: (card: RunCard) => void;
}
export interface Board { update(cards: RunCard[]): void; cards(): RunCard[] }

/** Framework-free kanban: data in, events out. Drag and drop plus Left/Right arrows on a focused card; Enter selects. */
export function board(el: HTMLElement, opts: BoardOptions): Board {
  const { lanes, onMove, onSelect } = opts;
  let state = opts.cards.map((c) => ({ ...c }));

  function move(id: string, lane: Lane, refocus = false): void {
    const c = state.find((x) => x.id === id);
    if (!c || c.lane === lane) return;
    const from = c.lane;
    c.lane = lane;
    render();
    onMove?.(c, from, lane);
    if (refocus) [...el.querySelectorAll<HTMLElement>(".yb-card")].find((n) => n.dataset.id === id)?.focus();
  }

  function cardEl(c: RunCard, l: LaneDef): HTMLElement {
    const d = document.createElement("div");
    d.className = "yb-card";
    d.draggable = true;
    d.tabIndex = 0;
    d.dataset.id = c.id;
    d.style.setProperty("--yb-c", l.color);
    const t = document.createElement("div");
    t.className = "yb-title";
    t.textContent = c.title;
    const m = document.createElement("div");
    m.className = "yb-meta";
    const parts = [c.id, c.slot, c.cost === null ? "$?" : `$${c.cost.toFixed(2)}`];
    for (const p of parts) if (p) { const s = document.createElement("span"); s.textContent = p; m.append(s); }
    if (c.budgetUsd !== undefined && c.cost !== null && c.cost >= c.budgetUsd) d.dataset.overBudget = "true";
    d.append(t, m);
    d.ondragstart = (e) => e.dataTransfer?.setData("text/plain", c.id);
    d.onclick = () => onSelect?.(c);
    d.onkeydown = (e) => {
      const i = lanes.findIndex((x) => x.id === c.lane);
      if (e.key === "ArrowRight" && i < lanes.length - 1) move(c.id, lanes[i + 1].id, true);
      else if (e.key === "ArrowLeft" && i > 0) move(c.id, lanes[i - 1].id, true);
      else if (e.key === "Enter") onSelect?.(c);
    };
    return d;
  }

  function render(): void {
    el.classList.add("yb");
    el.replaceChildren(
      ...lanes.map((l) => {
        const col = document.createElement("div");
        col.className = "yb-col";
        const items = state.filter((c) => c.lane === l.id);
        const h = document.createElement("h3");
        h.innerHTML = "<span></span><span></span>";
        h.children[0].textContent = l.title;
        h.children[1].textContent = String(items.length);
        const drop = document.createElement("div");
        drop.className = "yb-drop";
        drop.dataset.lane = l.id;
        drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("yb-over"); };
        drop.ondragleave = () => drop.classList.remove("yb-over");
        drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("yb-over"); move(e.dataTransfer?.getData("text/plain") ?? "", l.id); };
        drop.append(...items.map((c) => cardEl(c, l)));
        col.append(h, drop);
        return col;
      }),
    );
  }

  render();
  return { update(n) { state = n.map((c) => ({ ...c })); render(); }, cards: () => state };
}
