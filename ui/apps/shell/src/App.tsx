import { Dialog } from "@base-ui/react/dialog";
import { Tabs } from "@base-ui/react/tabs";
import { board, type Board } from "@yose/board";
import "@yose/board/src/board.css";
import { project, type RunCard, type RunStatus } from "@yose/contract";
import { status } from "@yose/status";
import "@yose/status/src/status.css";
import { transcript, type Transcript } from "@yose/transcript";
import "@yose/transcript/src/transcript.css";
import { useEffect, useRef, useState } from "react";
import { cost } from "@yose/cost";
import "@yose/cost/src/cost.css";
import { hold } from "@yose/hold";
import "@yose/hold/src/hold.css";
import { cards, costs, demoEvents, journal, questions } from "./fixture";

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

const START = Date.now() / 1000;
const baseStatus = (): RunStatus => ({
  harness: "claude-code", model: "sonnet-5.5", license: "work login", startedAt: START - 600, lastEventAt: START,
  turns: { last: 4, median: 6 }, tokens: { input: 18_000, output: 6_400, cacheRead: 410_000, cacheCreate: 52_000 },
  commands: { total: 14, failed: 2 }, costUsd: 0.42, sessionCostUsd: 3.18, compactions: 1,
  context: { used: 118_000, max: 200_000 }, quota: { label: "work login", remaining: 61, total: 100, resetsAt: START + 5400 },
});

function Cubes() {
  const kb = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const tr = useRef<HTMLDivElement>(null);
  const t = useRef<Transcript | null>(null);
  const b = useRef<Board | null>(null);
  const [selected, setSelected] = useState<RunCard | null>(null);
  const [paused, setPaused] = useState(false);
  const [mode, setMode] = useState("slots");
  const silent = useRef(false);

  useEffect(() => {
    b.current = board(kb.current!, {
      lanes: [...LANES],
      cards: cards.map((c, i) => ({ ...c, swim: mode === "slots" ? (c.slot ?? (i % 3 === 0 ? "slot-3" : undefined)) : "sandboxes" })),
      swimlanes: SWIM[mode],
      onMove: (c, from, to) => t.current?.push({ type: "system", text: `${c.id}: ${from} -> ${to}` }),
      onSelect: setSelected,
    });
  }, [mode]);

  useEffect(() => {
    const tx = transcript(tr.current!, { focus: true });
    t.current = tx;
    let st = baseStatus();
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
      if (e.type === "tool") st = { ...st, running: { text: e.text, startedAt: now }, commands: { ...st.commands, total: st.commands.total + 1 } };
      if (e.type === "error") st = { ...st, commands: { ...st.commands, failed: st.commands.failed + 1 } };
      st = { ...st, tokens: { ...st.tokens, output: (st.tokens.output ?? 0) + 120, cacheRead: (st.tokens.cacheRead ?? 0) + 4000 }, context: { ...st.context, used: (st.context.used ?? 0) + 900 } };
      sb.update(st);
    }, 700);
    const tick = setInterval(() => sb.tick(Date.now() / 1000), 1000);
    return () => { clearInterval(feed); clearInterval(tick); tx.clear(); };
  }, []);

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
        <h2>Agent · T-101</h2>
        <div ref={bar} />
        <div ref={tr} />
        <div className="bar">
          <button className="btn" onClick={() => { const p = !paused; t.current?.pause(p); setPaused(p); }}>{paused ? "resume" : "pause"}</button>
          <button className="btn" onClick={() => t.current?.filter("no-res")}>hide output</button>
          <button className="btn" onClick={() => t.current?.filter("all")}>show output</button>
          <button className="btn" onClick={() => { silent.current = !silent.current; }}>simulate silence</button>
        </div>
      </section>
      <Dialog.Root open={selected !== null} onOpenChange={(o) => !o && setSelected(null)}>
        <Dialog.Portal>
          <Dialog.Backdrop className="backdrop" />
          <Dialog.Popup className="dialog">
            <Dialog.Title>{selected?.title}</Dialog.Title>
            <p>
              {selected?.id} · lane {selected?.lane} ·{" "}
              {selected?.cost == null ? "cost unknown" : `$${selected.cost.toFixed(2)}`}
            </p>
            <Dialog.Close className="btn">Close</Dialog.Close>
          </Dialog.Popup>
        </Dialog.Portal>
      </Dialog.Root>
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
