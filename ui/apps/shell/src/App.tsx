import { Tabs } from "@base-ui/react/tabs";
import { board, type Board } from "@yose/board";
import "@yose/board/src/board.css";
import { capacity } from "@yose/capacity";
import "@yose/capacity/src/capacity.css";
import { floor } from "@yose/floor";
import "@yose/floor/src/floor.css";
import { compare, type Compare } from "@yose/compare";
import "@yose/compare/src/compare.css";
import type { Stage as StageT } from "@yose/stages";
import { RunFollow, floorCounts, health, needsYou, type EventLine, project, seenStore, summary, type JournalEntry, type RunCard, type RunControl, type Ticket } from "@yose/contract";
import { inferKind } from "@yose/transcript";
import { landing, type LandingState } from "@yose/landing";
import "@yose/landing/src/landing.css";
import { runPlace, stages } from "@yose/stages";
import "@yose/stages/src/stages.css";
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
import { fetchSnapshot, sendIntent, subscribe, type Snapshot } from "./live";
import { baseStatus, cards, costs, demoEvents, journal, lanes, needRuns, places, questions, queue, slots, stagesDemo, ticketFor, waitingRuns } from "./fixture";
import { compareFixture } from "@yose/compare/src/fixture";
import { landingFixture, landingNow } from "@yose/landing/src/fixture";

const seen = seenStore();
if (!seen.get("T-101")) seen.mark("T-101", Date.now() / 1000 + 8); // demo: part of the run reads as new since the last look

type Notify = (text: string) => void;

/** What the views show: the server's snapshot when there is one, else the sample data. `live` says which. */
type Data = Snapshot & { live: boolean };
const sample: Data = { live: false, cards, slots, queue, lanes, questions, needRuns, costs, tickets: {}, statuses: {} };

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
function TicketView({ card, tab, onTab, newSince, live, ticketData, stageData }: { card: RunCard; tab: string; onTab: (t: string) => void; newSince?: number; live?: boolean; ticketData?: Ticket; stageData?: StageT[] }) {
  const work = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const sum = useRef<HTMLDivElement>(null);
  const stg = useRef<HTMLDivElement>(null);
  const place = useRef<HTMLSpanElement>(null);
  const tr = useRef<HTMLDivElement>(null);
  const t = useRef<Transcript | null>(null);
  const [paused, setPaused] = useState(false);
  const silent = useRef(false);
  const view = useRef<{ update(t: Ticket): void } | null>(null);

  useEffect(() => {
    view.current = ticket(work.current!, ticketData ?? ticketFor(card));
  }, [card, ticketData]);

  useEffect(() => {
    const tx = transcript(tr.current!, { focus: true, newSince: newSince && newSince > 0 ? newSince : undefined });
    t.current = tx;
    if (live) {
      // a real run: follow its event file through the server, exactly as the follow page does
      const run = new RunFollow(Date.now() / 1000);
      const sb = status(bar.current!, run.status, { quietAfter: 60, stuckAfter: 180 });
      sum.current!.parentElement!.hidden = true;
      if (stageData?.length) stages(stg.current!, { stages: stageData, onSelect: (id) => tx.only(id) });
      let offset = 0;
      let stop = false;
      const poll = async (): Promise<void> => {
        try {
          const j = (await (await fetch(`api/runs/${encodeURIComponent(card.id)}/events?offset=${offset}`, { cache: "no-store" })).json()) as { offset: number; lines: EventLine[] };
          offset = j.offset;
          for (const l of j.lines) for (const e of run.push(l)) tx.push(e);
          if (j.lines.length) sb.update(run.status);
        } catch { /* the server is restarting; try again */ }
        if (!stop) setTimeout(poll, 700);
      };
      void poll();
      const tick = setInterval(() => sb.tick(Date.now() / 1000), 1000);
      return () => { stop = true; clearInterval(tick); tx.clear(); };
    }
    const start = Date.now() / 1000;
    let st = baseStatus(start);
    // demo thresholds are short so "quiet" and "maybe stuck" can be seen in seconds
    const sb = status(bar.current!, st, { quietAfter: 6, stuckAfter: 15 });
    const sg = stages(stg.current!, { stages: stagesDemo, onSelect: (id) => tx.only(id) });
    place.current?.replaceChildren();
    if (places[card.id]) place.current?.append(runPlace(places[card.id]));
    const events = [...project(journal), ...demoEvents];
    let i = 0;
    let vt = start;
    let calls = 0;
    const feed = setInterval(() => {
      if (silent.current || i >= events.length) return;
      const e0 = events[i++];
      // the demo's own clock: a call starts some seconds after the last one ended (the model's wait), and ends after its duration
      const gap = [0, 2, 12, 4, 3, 7][Math.min(5, ++calls)] ?? 3;
      if (e0.type === "tool" && e0.id && e0.ok === undefined) vt += gap;
      else if (e0.type === "tool" && e0.id && e0.ms !== undefined) vt += e0.ms / 1000;
      const e = e0.type === "tool" && e0.id ? { ...e0, ts: vt } : e0;
      tx.push(e);
      const now = Date.now() / 1000;
      st = { ...st, lastEventAt: now };
      if (e.type === "tool" && e.ok === undefined) st = { ...st, running: { text: e.text, startedAt: now }, commands: { ...st.commands, total: st.commands.total + 1 } };
      if (e.type === "tool" && e.ok !== undefined) st = { ...st, running: undefined };
      if (e.type === "error") st = { ...st, commands: { ...st.commands, failed: st.commands.failed + 1 } };
      st = { ...st, tokens: { ...st.tokens, output: (st.tokens.output ?? 0) + 120, cacheRead: (st.tokens.cacheRead ?? 0) + 4000 }, context: { ...st.context, used: (st.context.used ?? 0) + 900 } };
      sb.update(st);
    }, 900);
    const line = () => {
      const now = Date.now() / 1000;
      const h = health(st, now, { quietAfter: 6, stuckAfter: 15 });
      const r = st.running;
      const text = summary({
        now, health: h, attempt: 2, maxAttempts: 3, failedNode: "gate", withNow: false,
        running: r ? { text: r.text, kind: inferKind(r.text), startedAt: r.startedAt } : undefined,
        silentFor: now - st.lastEventAt,
      });
      sum.current!.textContent = text;
      sum.current!.parentElement!.hidden = text === "" && !place.current?.childElementCount;
    };
    line();
    const tick = setInterval(() => { sb.tick(Date.now() / 1000); line(); }, 1000);
    return () => { clearInterval(feed); clearInterval(tick); tx.clear(); void sg; };
  }, [live, !!stageData?.length]);

  return (
    <>
    <div ref={bar} />
    <div className="summary"><span ref={sum} /><span ref={place} className="place" /></div>
    <div ref={stg} hidden={live && !stageData?.length} />
    <Tabs.Root className="tabs inner" value={tab} onValueChange={(v) => onTab(String(v))}>
      <Tabs.List className="tablist">
        <Tabs.Tab className="tab" value="work">Work</Tabs.Tab>
        <Tabs.Tab className="tab" value="exec">Execution</Tabs.Tab>
      </Tabs.List>
      <Tabs.Panel className="panel" value="work" keepMounted><div ref={work} /></Tabs.Panel>
      <Tabs.Panel className="panel" value="exec" keepMounted>
        <div ref={tr} />
        {new URLSearchParams(location.search).has("demo") && <div className="bar demo">
          <span>demo controls</span>
          <button className="btn" onClick={() => { const p = !paused; t.current?.pause(p); setPaused(p); }}>{paused ? "resume feed" : "pause feed"}</button>
          <button className="btn" onClick={() => { silent.current = !silent.current; }}>simulate silence</button>
          <label className="btn" title="a file made by ui/tools/export_journal.py">
            load a real journal…
            <input type="file" accept="application/json,.json" hidden onChange={async (e) => {
              const f = e.target.files?.[0];
              if (!f) return;
              try {
                const entries = JSON.parse(await f.text()) as JournalEntry[];
                silent.current = true; // stop the demo feed; show the file instead
                t.current?.clear();
                for (const ev of project(entries)) t.current?.push(ev);
              } catch { alert("That file is not a journal export."); }
            }} />
          </label>
        </div>}
      </Tabs.Panel>
    </Tabs.Root>
    </>
  );
}

/** The factory's sign of life, visible on every tab: how many are working, stuck or waiting, and how long since anything moved. */
function Alive({ data }: { data: Data }) {
  const c = floorCounts(data.slots);
  const [last, setLast] = useState(Date.now() / 1000);
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    // demo: the factory's event stream is simulated; with a real server this is the newest event's time
    const beat = setInterval(() => { if (!data.live) setLast(Date.now() / 1000); }, 3500);
    const tick = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => { clearInterval(beat); clearInterval(tick); };
  }, [data.live]);
  const newest = Math.max(0, ...Object.values(data.statuses).map((x) => x.lastEventAt));
  const age = Math.max(0, Math.round(now - (data.live && newest > 0 ? newest : last)));
  const tone = c.stuck > 0 ? "bad" : age > 20 ? "warn" : "ok";
  const bits = [`${c.running} working`, c.stuck ? `${c.stuck} stuck` : "", c.waiting ? `${c.waiting} waiting` : ""].filter(Boolean);
  return <span className="alive" data-tone={tone} title="Everything the factory is doing right now"><i />{bits.join(" · ")} · last activity {age}s ago</span>;
}

function Cubes({ pick, notify, data }: { pick?: string; notify: Notify; data: Data }) {
  const kb = useRef<HTMLDivElement>(null);
  const b = useRef<Board | null>(null);
  const [selected, setSelected] = useState<RunCard | undefined>(data.cards[0]);
  const [tab, setTab] = useState("work");
  const [mode, setMode] = useState("slots");
  const [open, setOpen] = useState(false);
  const [lastSeen, setLastSeen] = useState(() => seen.get(data.cards[0]?.id ?? ""));
  const [comparing, setComparing] = useState(false);
  const ctl = (c: RunControl) => notify(`Sent: ${c.kind} ${c.ticket}${"text" in c ? ` "${c.text}"` : ""}. The runner does not take it yet.`);
  const [width, setWidth] = useState(() => Number(localStorage.getItem("yose-drawer")) || 0);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, []);
  function drag(e: React.PointerEvent) {
    e.preventDefault();
    const move = (m: PointerEvent) => {
      const w = Math.min(720, Math.max(420, window.innerWidth - m.clientX - 12));
      setWidth(w);
      localStorage.setItem("yose-drawer", String(w));
    };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }

  const boardCards = () => data.cards.map((c, i) => ({ ...c, swim: mode === "slots" ? (c.slot ?? (i % 3 === 0 ? "slot-3" : undefined)) : "sandboxes" }));
  /** Opening a ticket: remember when it was last looked at (for the "new since" divider), then count it as seen so its dot clears. */
  function openTicket(c: RunCard) {
    setLastSeen(seen.get(c.id));
    seen.mark(c.id, Date.now() / 1000);
    b.current?.update(boardCards());
    setSelected(c);
    setTab("work");
    setOpen(true);
  }
  useEffect(() => {
    const c = data.cards.find((x) => x.id === pick);
    if (c) openTicket(c);
  }, [pick]);

  useEffect(() => { b.current?.update(boardCards()); }, [data]);

  useEffect(() => {
    b.current = board(kb.current!, {
      lanes: [...LANES],
      cards: boardCards(),
      swimlanes: data.live && mode === "slots" ? data.slots.map((x) => ({ id: x.name, title: x.name, note: x.state === "free" ? "free" : undefined })) : SWIM[mode],
      seenAt: (id) => seen.get(id),
      onSelect: openTicket,
    });
  }, [mode, data.slots.length, data.live]);

  return (
    <div className="split" data-open={open} style={width ? ({ "--drawer": `${width}px` } as React.CSSProperties) : undefined}>
      <section className="box board-box">
        <h2>
          Board
          <select className="btn" value={mode} onChange={(e) => setMode(e.target.value)} aria-label="board layout">
            <option value="slots">Slot pool (pre-warmed)</option>
            <option value="sandboxes">Sandbox per task</option>
          </select>
        </h2>
        <div ref={kb} style={comparing ? { display: "none" } : undefined} />
        {comparing && <CompareView onClose={() => setComparing(false)} notify={notify} />}
      </section>
      {open && <div className="scrim" onClick={() => setOpen(false)} />}
      {open && selected && (
      <section className="box drawer">
        <div className="grip" onPointerDown={drag} onDoubleClick={() => { setWidth(0); localStorage.removeItem("yose-drawer"); }} title="drag to resize, double-click to reset" />
        <h2>{selected.id} <span className="ttl">{selected.title}</span><span className="grow" />{(selected.lane === "run" || selected.lane === "gate" || selected.id === "T-101") && <TicketMenu card={selected} onControl={(c) => (data.live && (c.kind === "stop" || c.kind === "retry") ? void sendIntent({ run: c.ticket, kind: c.kind }).then(notify) : ctl(c))} onCompare={() => setComparing(true)} />}<button className="btn" onClick={() => setOpen(false)} aria-label="close drawer" title="close (Esc)">✕</button></h2>
        <TicketView key={selected.id} card={selected} tab={tab} onTab={setTab} newSince={lastSeen} live={data.live} ticketData={data.tickets[selected.id]} stageData={data.stages?.[selected.id]} />
      </section>
      )}
    </div>
  );
}

/** The ticket's less common actions, behind one menu so the drawer stays calm. They send intents; nothing changes until the runner reports it. */
function TicketMenu({ card, onControl, onCompare }: { card: RunCard; onControl: (c: RunControl) => void; onCompare: () => void }) {
  const [steer, setSteer] = useState("");
  const live = card.lane === "run" || card.lane === "gate";
  return (
    <details className="menu">
      <summary className="btn" aria-label="more actions">⋯</summary>
      <div className="menu-pop">
        {live && <button className="btn" onClick={() => onControl({ kind: "park", ticket: card.id })} title="Pause this run and free its slot">Park</button>}
        {live && <button className="btn" onClick={() => { if (window.confirm(`Stop ${card.id}? The agent ends and the slot is released.`)) onControl({ kind: "stop", ticket: card.id }); }}>Stop</button>}
        {live && <input className="steer" value={steer} placeholder="Tell the agent…" aria-label="tell the agent" onChange={(e) => setSteer(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && steer.trim()) { onControl({ kind: "steer", ticket: card.id, text: steer.trim() }); setSteer(""); } }} />}
        {card.id === "T-101" && <button className="btn" onClick={onCompare} title="Same ticket, two workflows, side by side">Compare trials</button>}
      </div>
    </details>
  );
}

function CompareView({ onClose, notify }: { onClose: () => void; notify: Notify }) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let data: Compare = compareFixture;
    const c = compare(el.current!, data, {
      onPick: (id) => { data = { ...data, winner: id === "" ? undefined : id === data.a.id ? "a" : "b" }; c.update(data); notify(id ? `Picked ${id}.` : "Pick undone."); },
      onOpen: (id) => notify(`Open run ${id}: not wired in the demo.`),
    });
  }, []);
  return (<><div className="bar"><button className="btn" onClick={onClose}>← back to the board</button></div><div ref={el} /></>);
}

function Landing({ notify, data }: { notify: Notify; data: Data }) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const shift = Date.now() / 1000 - landingNow(); // the fixture has its own clock; bring it to now
    const real = data.live ? data.landing : undefined;
    let state: LandingState = real ?? { ...landingFixture, items: landingFixture.items.map((i) => ({ ...i, since: i.since + shift })) };
    const l = landing(el.current!, {
      ...state,
      onApprove: (i) => { state = { ...state, items: state.items.map((x) => (x.pr === i.pr ? { ...x, state: "queued", position: 1, since: Date.now() / 1000 } : x)) }; l.update(state); notify(`Approved #${i.pr} at ${i.head.slice(0, 7)}.`); },
      onHold: (i) => notify(`Kept #${i.pr} held.`),
      onUndo: (i) => { state = { ...state, items: state.items.map((x) => (x.pr === i.pr ? { ...x, state: "undone" } : x)) }; l.update(state); notify(`Undo requested for #${i.pr}.`); },
      onOpen: (i) => { const u = (i as { url?: string }).url; if (u) window.open(u, "_blank", "noopener"); else notify(`Open #${i.pr}: not wired in the demo.`); },
    });
    const t = setInterval(() => l.tick(), 1000);
    return () => clearInterval(t);
  }, [data.live, JSON.stringify(data.landing?.items.map((i) => i.pr + i.state))]);
  return <section className="box single"><h2>Landing</h2><div ref={el} /></section>;
}

function Hold({ data, notify }: { data: Data; notify: Notify }) {
  const el = useRef<HTMLDivElement>(null);
  const cube = useRef<ReturnType<typeof hold> | null>(null);
  const needs = needsYou(data.questions, data.needRuns, Date.now() / 1000);
  const local = useRef(needs);
  useEffect(() => {
    cube.current = hold(el.current!, {
      questions: local.current,
      onAnswer: (q, answer) => {
        if (q.id.startsWith("land-")) { const u = (q as { url?: string }).url; if (u) window.open(u, "_blank", "noopener"); return; }
        if (data.live) {
          // an intent: the question is marked answered only when the runner confirms it in a later snapshot
          const run = q.run;
          void sendIntent({ run, kind: q.kind === "gate" ? "approve" : "answer", question: q.id, value: answer }).then(notify);
          return;
        }
        local.current = local.current.map((x) => (x.id === q.id ? { ...x, answer } : x));
        cube.current?.update(local.current);
      },
    });
  }, [data.live]);
  useEffect(() => { local.current = needs; cube.current?.update(needs); }, [data]);
  return <section className="box single"><h2>Needs you</h2><div ref={el} /></section>;
}

function Floor({ onOpen, data }: { onOpen: (id: string) => void; data: Data }) {
  const el = useRef<HTMLDivElement>(null);
  const f = useRef<ReturnType<typeof floor> | null>(null);
  useEffect(() => {
    f.current = floor(el.current!, { slots: data.slots, queue: data.queue, onSelect: onOpen });
    const t = setInterval(() => f.current?.tick(), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => { f.current?.update(data.slots, data.queue); }, [data]);
  return <section className="box single"><h2>Floor</h2><div ref={el} /></section>;
}

function Capacity({ onOpen, data }: { onOpen: (id: string) => void; data: Data }) {
  const el = useRef<HTMLDivElement>(null);
  const c = useRef<ReturnType<typeof capacity> | null>(null);
  useEffect(() => { el.current!.replaceChildren(); c.current = capacity(el.current!, data.lanes, { onTicket: onOpen, waitingRuns: data.live ? data.waitingRuns ?? [] : waitingRuns }); }, [data.waitingRuns?.length, data.live]);
  useEffect(() => { c.current?.update(data.lanes); }, [data]);
  return <section className="box single"><h2>Plans</h2><div ref={el} /></section>;
}

function Cost({ data }: { data: Data }) {
  const el = useRef<HTMLDivElement>(null);
  const c = useRef<ReturnType<typeof cost> | null>(null);
  useEffect(() => { c.current = cost(el.current!, data.costs); }, []);
  useEffect(() => { c.current?.update(data.costs); }, [data]);
  return <section className="box single"><h2>Cost</h2><div ref={el} /></section>;
}

export function App() {
  const [top, setTop] = useState("board");
  const [pick, setPick] = useState<string>();
  const open = (id: string) => { setPick(id); setTop("board"); };
  const [data, setData] = useState<Data>(sample);
  useEffect(() => {
    // Served by the local server: show its state, kept live. Anywhere else (the hosted preview) there is none, so the sample data stays.
    let stop = () => {};
    void fetchSnapshot().then((s) => {
      if (!s) return;
      setData({ ...s, live: true });
      stop = subscribe((n) => setData({ ...n, live: true }));
    });
    return () => stop();
  }, []);
  const needCount = needsYou(data.questions, data.needRuns, Date.now() / 1000).length;
  const [toast, setToast] = useState("");
  const notify: Notify = (t) => { setToast(t); window.setTimeout(() => setToast(""), 4000); };
  return (
    <>
      <header>
        Yose factory
        <Alive data={data} />
        <button className="btn need" onClick={() => setTop("hold")} title="Things waiting for you">🙋 {needCount} need you</button>
      </header>
      <Tabs.Root className="tabs" value={top} onValueChange={(v) => setTop(String(v))}>
        <Tabs.List className="tablist">
          <Tabs.Tab className="tab" value="board">Board</Tabs.Tab>
          <Tabs.Tab className="tab" value="floor">Floor</Tabs.Tab>
          <Tabs.Tab className="tab" value="landing">Landing</Tabs.Tab>
          <Tabs.Tab className="tab" value="hold">Needs you ({needCount})</Tabs.Tab>
          <Tabs.Tab className="tab" value="capacity">Budget</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel className="panel" value="board"><Cubes pick={pick} notify={notify} data={data} /></Tabs.Panel>
        <Tabs.Panel className="panel" value="floor"><Floor onOpen={open} data={data} /></Tabs.Panel>
        <Tabs.Panel className="panel" value="landing"><Landing notify={notify} data={data} /></Tabs.Panel>
        <Tabs.Panel className="panel" value="hold"><Hold data={data} notify={notify} /></Tabs.Panel>
        <Tabs.Panel className="panel" value="capacity"><Capacity onOpen={open} data={data} /><Cost data={data} /></Tabs.Panel>
      </Tabs.Root>
      {toast && <div className="toast" role="status">{toast}</div>}
    </>
  );
}
