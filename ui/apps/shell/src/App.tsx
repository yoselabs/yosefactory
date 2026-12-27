import { Tabs } from "@base-ui/react/tabs";
import { board, type Board } from "@yose/board";
import "@yose/board/src/board.css";
import { project, type RunCard, type Ticket } from "@yose/contract";
import { cost } from "@yose/cost";
import "@yose/cost/src/cost.css";
import { hold } from "@yose/hold";
import "@yose/hold/src/hold.css";
import { status } from "@yose/status";
import "@yose/status/src/status.css";
import { ticket } from "@yose/ticket";
import "@yose/ticket/src/ticket.css";
import { transcript, type Transcript } from "@yose/transcript";
import "@yose/transcript/src/transcript.css";
import { useEffect, useRef, useState } from "react";
import { baseStatus, cards, costs, demoEvents, journal, questions, ticketFor } from "./fixture";

const LANES = [
  { id: "ready", title: "Ready", color: "#7f8799" },
  { id: "run", title: "Running", color: "#7aa2f7" },
  { id: "gate", title: "Gate", color: "#e0af68" },
  { id: "hold", title: "Owner hold", color: "#f7768e" },
  { id: "done", title: "Landed", color: "#9ece6a" },
] as const;

const SWIM: Record<string, { id: string; title: string; note?: string }[]> = {
  slots: [
    { id: "slot-1", title: "slot-1", note: "warm checkout" },
    { id: "slot-2", title: "slot-2", note: "warm checkout" },
    { id: "slot-3", title: "slot-3", note: "free" },
  ],
  sandboxes: [{ id: "sandboxes", title: "New sandbox per task", note: "cold start each" }],
};

/** The right-hand side for one ticket: Work (what are we doing) first, Execution (what is the agent doing) second. */
function TicketView({ card, tab, onTab }: { card: RunCard; tab: string; onTab: (t: string) => void }) {
  const work = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const tr = useRef<HTMLDivElement>(null);
  const t = useRef<Transcript | null>(null);
  const [paused, setPaused] = useState(false);
  const silent = useRef(false);
  const view = useRef<{ update(t: Ticket): void } | null>(null);

  useEffect(() => {
    view.current = ticket(work.current!, ticketFor(card));
  }, [card]);

  useEffect(() => {
    const tx = transcript(tr.current!, { focus: true });
    t.current = tx;
    const start = Date.now() / 1000;
    let st = baseStatus(start);
    // demo thresholds are short so "quiet" and "maybe stuck" can be seen in seconds
    const sb = status(bar.current!, st, { quietAfter: 6, stuckAfter: 15 });
    const events = [...project(journal), ...demoEvents];
    let i = 0;
    const feed = setInterval(() => {
      if (silent.current || i >= events.length) return;
      const e = events[i++];
      tx.push(e);
      const now = Date.now() / 1000;
      st = { ...st, lastEventAt: now };
      if (e.type === "tool" && e.ok === undefined) st = { ...st, running: { text: e.text, startedAt: now }, commands: { ...st.commands, total: st.commands.total + 1 } };
      if (e.type === "tool" && e.ok !== undefined) st = { ...st, running: undefined };
      if (e.type === "error") st = { ...st, commands: { ...st.commands, failed: st.commands.failed + 1 } };
      st = { ...st, tokens: { ...st.tokens, output: (st.tokens.output ?? 0) + 120, cacheRead: (st.tokens.cacheRead ?? 0) + 4000 }, context: { ...st.context, used: (st.context.used ?? 0) + 900 } };
      sb.update(st);
    }, 900);
    const tick = setInterval(() => sb.tick(Date.now() / 1000), 1000);
    return () => { clearInterval(feed); clearInterval(tick); tx.clear(); };
  }, []);

  return (
    <Tabs.Root className="tabs inner" value={tab} onValueChange={(v) => onTab(String(v))}>
      <Tabs.List className="tablist">
        <Tabs.Tab className="tab" value="work">Work</Tabs.Tab>
        <Tabs.Tab className="tab" value="exec">Execution</Tabs.Tab>
      </Tabs.List>
      <Tabs.Panel className="panel" value="work" keepMounted><div ref={work} /></Tabs.Panel>
      <Tabs.Panel className="panel" value="exec" keepMounted>
        <div ref={bar} />
        <div ref={tr} />
        <div className="bar">
          <button className="btn" onClick={() => { const p = !paused; t.current?.pause(p); setPaused(p); }}>{paused ? "resume" : "pause"}</button>
          <button className="btn" onClick={() => t.current?.filter("no-res")}>hide output</button>
          <button className="btn" onClick={() => t.current?.filter("all")}>show output</button>
          <button className="btn" onClick={() => { silent.current = !silent.current; }}>simulate silence</button>
        </div>
      </Tabs.Panel>
    </Tabs.Root>
  );
}

function Cubes() {
  const kb = useRef<HTMLDivElement>(null);
  const b = useRef<Board | null>(null);
  const [selected, setSelected] = useState<RunCard>(cards[0]);
  const [tab, setTab] = useState("work");
  const [mode, setMode] = useState("slots");

  useEffect(() => {
    b.current = board(kb.current!, {
      lanes: [...LANES],
      cards: cards.map((c, i) => ({ ...c, swim: mode === "slots" ? (c.slot ?? (i % 3 === 0 ? "slot-3" : undefined)) : "sandboxes" })),
      swimlanes: SWIM[mode],
      onSelect: (c) => { setSelected(c); setTab("work"); },
    });
  }, [mode]);

  return (
    <div className="split">
      <section className="box">
        <h2>
          Board
          <select className="btn" value={mode} onChange={(e) => setMode(e.target.value)} aria-label="board layout">
            <option value="slots">Slot pool (pre-warmed)</option>
            <option value="sandboxes">Sandbox per task</option>
          </select>
        </h2>
        <div ref={kb} />
      </section>
      <section className="box">
        <h2>{selected.id} · {selected.title}</h2>
        <TicketView key={selected.id} card={selected} tab={tab} onTab={setTab} />
      </section>
    </div>
  );
}

function Hold() {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let state = questions;
    const h = hold(el.current!, {
      questions: state,
      // The inbox sends an intent; this demo plays the runner by confirming it straight away.
      onAnswer: (q, answer) => {
        state = state.map((x) => (x.id === q.id ? { ...x, answer } : x));
        h.update(state);
      },
    });
  }, []);
  return <section className="box single"><h2>Owner hold</h2><div ref={el} /></section>;
}

function Cost() {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => { cost(el.current!, costs); }, []);
  return <section className="box single"><h2>Cost</h2><div ref={el} /></section>;
}

export function App() {
  return (
    <>
      <header>Yose factory</header>
      <Tabs.Root className="tabs" defaultValue="board">
        <Tabs.List className="tablist">
          <Tabs.Tab className="tab" value="board">Board</Tabs.Tab>
          <Tabs.Tab className="tab" value="hold">Owner hold</Tabs.Tab>
          <Tabs.Tab className="tab" value="cost">Cost</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel className="panel" value="board">
          <Cubes />
        </Tabs.Panel>
        <Tabs.Panel className="panel" value="hold"><Hold /></Tabs.Panel>
        <Tabs.Panel className="panel" value="cost"><Cost /></Tabs.Panel>
      </Tabs.Root>
    </>
  );
}
