import { Dialog } from "@base-ui/react/dialog";
import { Tabs } from "@base-ui/react/tabs";
import { board } from "@yose/board";
import "@yose/board/src/board.css";
import { project, type RunCard } from "@yose/contract";
import { transcript, type Transcript } from "@yose/transcript";
import "@yose/transcript/src/transcript.css";
import { useEffect, useRef, useState } from "react";
import { cards, journal } from "./fixture";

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
    const events = project(journal);
    let i = 0;
    const id = setInterval(() => {
      if (i < events.length) tx.push(events[i++]);
    }, 600);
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

export function App() {
  return (
    <>
      <header>Yose factory</header>
      <Tabs.Root className="tabs" defaultValue="board">
        <Tabs.List className="tablist">
          <Tabs.Tab className="tab" value="board">Board</Tabs.Tab>
          <Tabs.Tab className="tab" value="hold" disabled>Owner hold (later)</Tabs.Tab>
          <Tabs.Tab className="tab" value="cost" disabled>Cost (later)</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel className="panel" value="board">
          <Cubes />
        </Tabs.Panel>
      </Tabs.Root>
    </>
  );
}
