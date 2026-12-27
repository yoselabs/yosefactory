import { Dialog } from "@base-ui/react/dialog";
import { Tabs } from "@base-ui/react/tabs";
import { board } from "@yose/board";
import "@yose/board/src/board.css";
import { project, type RunCard } from "@yose/contract";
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

function Cubes() {
  const kb = useRef<HTMLDivElement>(null);
  const tr = useRef<HTMLDivElement>(null);
  const t = useRef<Transcript | null>(null);
  const [selected, setSelected] = useState<RunCard | null>(null);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    board(kb.current!, {
      lanes: [...LANES],
      cards,
      onMove: (c, from, to) => t.current?.push({ type: "system", text: `${c.id}: ${from} -> ${to}` }),
      onSelect: setSelected,
    });
    const tx = transcript(tr.current!);
    t.current = tx;
    const events = [...project(journal), ...demoEvents];
    let i = 0;
    const id = setInterval(() => {
      if (i < events.length) tx.push(events[i++]);
    }, 250);
    return () => {
      clearInterval(id);
      tx.clear();
    };
  }, []);

  return (
    <div className="split">
      <section className="box">
        <h2>Board</h2>
        <div ref={kb} />
      </section>
      <section className="box">
        <h2>Transcript</h2>
        <div ref={tr} />
        <div className="bar">
          <button
            className="btn"
            onClick={() => {
              const p = !paused;
              t.current?.pause(p);
              setPaused(p);
            }}
          >
            {paused ? "resume" : "pause"}
          </button>
          <button className="btn" onClick={() => t.current?.filter("no-res")}>hide output</button>
          <button className="btn" onClick={() => t.current?.filter("all")}>show output</button>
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
