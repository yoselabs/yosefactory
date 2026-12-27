import { totalSpent, type CostRow } from "@yose/contract";

export interface Cost { update(rows: CostRow[]): void }

/** Cost strip: one bar per run against its ceiling, unknown usage drawn as "?" (never 0), total with the unknown count. */
export function cost(el: HTMLElement, rows: CostRow[]): Cost {
  function render(rs: CostRow[]): void {
    el.classList.add("yc");
    const t = totalSpent(rs);
    const head = document.createElement("div");
    head.className = "yc-total";
    head.textContent = `total $${t.known.toFixed(2)}` + (t.unknown ? ` + ${t.unknown} unknown` : "");
    const lines = rs.map((r) => {
      const d = document.createElement("div");
      d.className = "yc-row";
      const name = document.createElement("span");
      name.textContent = r.run;
      const bar = document.createElement("span");
      bar.className = "yc-bar";
      const val = document.createElement("span");
      if (r.spent === null) {
        bar.dataset.unknown = "true";
        val.textContent = "?";
      } else {
        const ceil = r.budgetUsd ?? 0;
        const fill = document.createElement("i");
        fill.style.width = `${ceil > 0 ? Math.min(100, (r.spent / ceil) * 100) : 0}%`;
        bar.append(fill);
        if (ceil > 0 && r.spent >= ceil) d.dataset.over = "true";
        val.textContent = `$${r.spent.toFixed(2)}` + (ceil > 0 ? ` / $${ceil.toFixed(2)}` : "");
      }
      d.append(name, bar, val);
      return d;
    });
    el.replaceChildren(head, ...lines);
  }
  render(rows);
  return { update: render };
}
