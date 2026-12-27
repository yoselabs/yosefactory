import { Tabs } from "@base-ui/react/tabs";
import "@yose/board/src/board.css";
import { capacity } from "@yose/capacity";
import "@yose/capacity/src/capacity.css";
import { briefing, type Day, runLine, sampleDay } from "@yose/briefing";
import "@yose/briefing/src/briefing.css";
import { timeline } from "@yose/timeline";
import "@yose/timeline/src/timeline.css";
import { ACTION_LABEL, type HoldQuestion, type RunLine, rankWarnings, type Warning, type WarningAction, warningIcon } from "@yose/contract";
import { dayFromSnapshot } from "./dayLive";
import "@yose/floor/src/floor.css";
import { type Compare, compare, makeDiffs, type Trial } from "@yose/compare";
import "@yose/compare/src/compare.css";
import {
  type EventLine,
  floorCounts,
  health,
  type JournalEntry,
  needsYou,
  project,
  type RunCard,
  type RunControl,
  RunFollow,
  seenStore,
  summary,
  type Ticket,
} from "@yose/contract";
import { type LandingState, landing } from "@yose/landing";
import type { Stage as StageT } from "@yose/stages";
import { inferKind } from "@yose/transcript";
import "@yose/landing/src/landing.css";
import { runPlace, stages } from "@yose/stages";
import "@yose/stages/src/stages.css";
import "@yose/cost/src/cost.css";
import "@yose/hold/src/hold.css";
import { status } from "@yose/status";
import "@yose/status/src/status.css";
import { ticket } from "@yose/ticket";
import "@yose/ticket/src/ticket.css";
import { type Transcript, transcript } from "@yose/transcript";
import "@yose/transcript/src/transcript.css";
import { compareFixture } from "@yose/compare/src/fixture";
import { landingFixture, landingNow } from "@yose/landing/src/fixture";
import { useEffect, useRef, useState } from "react";
import { baseStatus, cards, costs, demoEvents, journal, lanes, needRuns, places, questions, queue, slots, stagesDemo, ticketFor, waitingRuns } from "./fixture";
import { fetchSnapshot, type Snapshot, sendIntent, subscribe } from "./live";

const seen = seenStore();
if (!seen.get("T-101")) seen.mark("T-101", Date.now() / 1000 + 8); // demo: part of the run reads as new since the last look

type Notify = (text: string) => void;

/** What the views show: the server's snapshot when there is one, else the sample data. `live` says which. */
type Data = Snapshot & { live: boolean };
const sample: Data = { live: false, cards, slots, queue, lanes, questions, needRuns, costs, tickets: {}, statuses: {} };

const _LANES = [
  { id: "ready", title: "Ready", color: "#7f8799" },
  { id: "run", title: "Running", color: "#7aa2f7" },
  { id: "gate", title: "Gate", color: "#e0af68" },
  { id: "hold", title: "Owner hold", color: "#f7768e" },
  { id: "done", title: "Landed", color: "#9ece6a" },
] as const;

const _SWIM: Record<string, { id: string; title: string; note?: string }[]> = {
  slots: [
    { id: "slot-1", title: "slot-1", note: "warm checkout" },
    { id: "slot-2", title: "slot-2", note: "warm checkout" },
    { id: "slot-3", title: "slot-3", note: "free" },
  ],
  sandboxes: [{ id: "sandboxes", title: "New sandbox per task", note: "cold start each" }],
};

/** The right-hand side for one ticket: Work (what are we doing) first, Execution (what is the agent doing) second. */
function TicketView({
  card,
  tab,
  onTab,
  newSince,
  live,
  ticketData,
  stageData,
  blocked,
}: {
  card: RunCard;
  tab: string;
  onTab: (t: string) => void;
  newSince?: number;
  live?: boolean;
  ticketData?: Ticket;
  stageData?: StageT[];
  blocked?: boolean;
}) {
  const blockedRef = useRef(!!blocked);
  blockedRef.current = !!blocked;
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
      const sb = status(bar.current!, run.status, { quietAfter: 60, stuckAfter: 180, blocked: () => blockedRef.current });
      sum.current!.parentElement!.hidden = true;
      if (stageData?.length) stages(stg.current!, { stages: stageData, onSelect: (id) => tx.only(id) });
      let offset = 0;
      let stop = false;
      const poll = async (): Promise<void> => {
        try {
          const j = (await (await fetch(`api/runs/${encodeURIComponent(card.id)}/events?offset=${offset}`, { cache: "no-store" })).json()) as {
            offset: number;
            lines: EventLine[];
          };
          offset = j.offset;
          for (const l of j.lines) for (const e of run.push(l)) tx.push(e);
          if (j.lines.length) sb.update(run.status);
        } catch {
          /* the server is restarting; try again */
        }
        if (!stop) setTimeout(poll, 700);
      };
      void poll();
      const tick = setInterval(() => sb.tick(Date.now() / 1000), 1000);
      return () => {
        stop = true;
        clearInterval(tick);
        tx.clear();
      };
    }
    const start = Date.now() / 1000;
    let st = baseStatus(start);
    // demo thresholds are short so "quiet" and "maybe stuck" can be seen in seconds
    const sb = status(bar.current!, st, { quietAfter: 6, stuckAfter: 15 });
    const sg = stages(stg.current!, { stages: stagesDemo, onSelect: (id) => tx.only(id) });
    place.current?.replaceChildren();
    const here = places[card.id];
    if (here) place.current?.append(runPlace(here));
    const events = [...project(journal), ...demoEvents];
    let i = 0;
    let vt = start;
    let calls = 0;
    const feed = setInterval(() => {
      if (silent.current || i >= events.length) return;
      const e0 = events[i++];
      if (!e0) return;
      // the demo's own clock: a call starts some seconds after the last one ended (the model's wait), and ends after its duration
      const gap = [0, 2, 12, 4, 3, 7][Math.min(5, ++calls)] ?? 3;
      if (e0.type === "tool" && e0.id && e0.ok === undefined) vt += gap;
      else if (e0.type === "tool" && e0.id && e0.ms !== undefined) vt += e0.ms / 1000;
      const e = e0.type === "tool" && e0.id ? { ...e0, ts: vt } : e0;
      tx.push(e);
      const now = Date.now() / 1000;
      st = { ...st, lastEventAt: now };
      if (e.type === "tool" && e.ok === undefined)
        st = { ...st, running: { text: e.text, startedAt: now }, commands: { ...st.commands, total: st.commands.total + 1 } };
      if (e.type === "tool" && e.ok !== undefined) st = { ...st, running: undefined };
      if (e.type === "error") st = { ...st, commands: { ...st.commands, failed: st.commands.failed + 1 } };
      st = {
        ...st,
        tokens: { ...st.tokens, output: (st.tokens.output ?? 0) + 120, cacheRead: (st.tokens.cacheRead ?? 0) + 4000 },
        context: { ...st.context, used: (st.context.used ?? 0) + 900 },
      };
      sb.update(st);
    }, 900);
    const line = () => {
      const now = Date.now() / 1000;
      const h = health(st, now, { quietAfter: 6, stuckAfter: 15 });
      const r = st.running;
      const text = summary({
        now,
        health: h,
        attempt: 2,
        maxAttempts: 3,
        failedNode: "gate",
        withNow: false,
        running: r ? { text: r.text, kind: inferKind(r.text), startedAt: r.startedAt } : undefined,
        silentFor: now - st.lastEventAt,
      });
      sum.current!.textContent = text;
      sum.current!.parentElement!.hidden = text === "" && !place.current?.childElementCount;
    };
    line();
    const tick = setInterval(() => {
      sb.tick(Date.now() / 1000);
      line();
    }, 1000);
    return () => {
      clearInterval(feed);
      clearInterval(tick);
      tx.clear();
      void sg;
    };
  }, [live, !!stageData?.length]);

  return (
    <>
      <div ref={bar} />
      <div className="summary">
        <span ref={sum} />
        <span ref={place} className="place" />
      </div>
      <div className="stg" ref={stg} hidden={live && !stageData?.length} />
      <Tabs.Root className="tabs inner" value={tab} onValueChange={(v) => onTab(String(v))}>
        <Tabs.List className="tablist">
          <Tabs.Tab className="tab" value="work">
            Work
          </Tabs.Tab>
          <Tabs.Tab className="tab" value="exec">
            Execution
          </Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel className="panel" value="work" keepMounted>
          <div ref={work} />
        </Tabs.Panel>
        <Tabs.Panel className="panel" value="exec" keepMounted>
          <div ref={tr} />
          {new URLSearchParams(location.search).has("demo") && (
            <div className="bar demo">
              <span>demo controls</span>
              <button
                type="button"
                className="btn"
                onClick={() => {
                  const p = !paused;
                  t.current?.pause(p);
                  setPaused(p);
                }}
              >
                {paused ? "resume feed" : "pause feed"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => {
                  silent.current = !silent.current;
                }}
              >
                simulate silence
              </button>
              <label className="btn" title="a file made by ui/tools/export_journal.py">
                load a real journal…
                <input
                  type="file"
                  accept="application/json,.json"
                  hidden
                  onChange={async (e) => {
                    const f = e.target.files?.[0];
                    if (!f) return;
                    try {
                      const entries = JSON.parse(await f.text()) as JournalEntry[];
                      silent.current = true; // stop the demo feed; show the file instead
                      t.current?.clear();
                      for (const ev of project(entries)) t.current?.push(ev);
                    } catch {
                      alert("That file is not a journal export.");
                    }
                  }}
                />
              </label>
            </div>
          )}
        </Tabs.Panel>
      </Tabs.Root>
    </>
  );
}

/** The factory's sign of life, visible on every tab: how many are working, stuck or waiting, and how long since anything moved. */
function Alive({ data, day }: { data: Data; day?: Day }) {
  const c = day
    ? {
        running: day.runs.filter((r) => ["stage", "answer", "setup"].includes(r.position.stop)).length,
        stuck: day.warnings.filter((w) => w.kind === "stuck" && !w.dismissed).length,
        waiting: day.runs.filter((r) => r.position.stop === "quota").length,
      }
    : floorCounts(data.slots);
  const [last, setLast] = useState(Date.now() / 1000);
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    // demo: the factory's event stream is simulated; with a real server this is the newest event's time
    const beat = setInterval(() => {
      if (!data.live) setLast(Date.now() / 1000);
    }, 3500);
    const tick = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => {
      clearInterval(beat);
      clearInterval(tick);
    };
  }, [data.live]);
  const newest = Math.max(0, ...Object.values(data.statuses).map((x) => x.lastEventAt));
  const age = Math.max(0, Math.round(now - (data.live && newest > 0 ? newest : last)));
  const tone = c.stuck > 0 ? "bad" : age > 20 ? "warn" : "ok";
  const bits = [`${c.running} working`, c.stuck ? `${c.stuck} stuck` : "", c.waiting ? `${c.waiting} waiting` : ""].filter(Boolean);
  return (
    <span className="alive" data-tone={tone} title="Everything the factory is doing right now">
      <i />
      {bits.join(" · ")} · last activity {age}s ago
    </span>
  );
}

const cardFromRun = (r: RunLine): RunCard => ({
  id: r.ticket.id,
  title: r.ticket.title,
  lane: r.position.stop === "look" ? "hold" : ["stage", "answer", "quota", "setup"].includes(r.position.stop) ? "run" : "ready",
  slot: r.slot,
  cost: r.costUsd,
  elapsedSec: r.activeSec ?? undefined,
});
type Focus = { warning?: string; stage?: string };
interface WarnApi {
  onWarning: (w: Warning, verdict: "expected" | "real", action?: WarningAction) => void;
}

/** The ticket's own line and its warnings, on top of the drawer: the same thing the row and the hover card show, at the third size. */
function RunHeader({ run, warnings, now, onWarning, focus }: { run: RunLine; warnings: Warning[]; now: number; focus?: string } & WarnApi) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    el.current?.replaceChildren(runLine(run, { now, showSlot: true }));
  }, [run, now]);
  const mine = warnings.filter((w) => w.run === run.id || w.runs?.includes(run.id));
  return (
    <div className="run-head">
      <div ref={el} />
      {mine.map((w) => (
        <div key={w.id} className="run-warn" data-bad={w.severity === "bad"} data-dismissed={!!w.dismissed} data-focus={focus === w.id}>
          <span title={w.evidence[0]?.label}>
            {warningIcon(w.kind)} {w.text}
          </span>
          {w.dismissed ? (
            <em>dismissed as {w.dismissed.verdict}</em>
          ) : (
            <>
              <button type="button" className="btn" onClick={() => onWarning(w, "expected")}>
                ✓ Expected
              </button>
              {w.actions[0] && (
                <button type="button" className="btn" onClick={() => onWarning(w, "real", w.actions[0])}>
                  {ACTION_LABEL[w.actions[0]]}
                </button>
              )}
            </>
          )}
        </div>
      ))}
      <div className="run-quiet">
        {run.workflow.experiment ? `🧪 ${run.workflow.experiment.name} · ` : ""}
        {run.workflow.name}@v{run.workflow.version}
        {run.baseline ? ` · usual from ${run.baseline.n} runs` : " · no baseline yet"}
      </div>
    </div>
  );
}

function BriefingView({
  day,
  needs,
  onOpen,
  onWarning,
  onAnswer,
  goto,
  notify,
  live,
}: {
  day: Day;
  needs: HoldQuestion[];
  onOpen: (id: string, f?: Focus) => void;
  onAnswer: (q: HoldQuestion, a: string) => void;
  goto: (v: string) => void;
  notify: Notify;
  live: boolean;
} & WarnApi) {
  const el = useRef<HTMLDivElement>(null);
  const cube = useRef<ReturnType<typeof briefing> | null>(null);
  const cb = useRef({ onOpen, onWarning, onAnswer });
  cb.current = { onOpen, onWarning, onAnswer };
  useEffect(() => {
    cube.current = briefing(el.current!, {
      onOpen: (id, f) => cb.current.onOpen(id, f),
      onWarning: (w, v, a) => cb.current.onWarning(w, v, a),
      onAnswer: (q, a) => cb.current.onAnswer(q, a),
      onUndo: live ? undefined : (pr) => notify(`Undo requested for #${pr}.`),
      onFloor: () => goto("floor"),
      onTrials: () => goto("trials"),
      sinceLabel: new Date(day.lastSeen * 1000).toTimeString().slice(0, 5),
    });
    const t = setInterval(() => cube.current?.tick(), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    cube.current?.update(day, needs);
  }, [day, needs]);
  return (
    <section className="box single">
      <div ref={el} />
    </section>
  );
}

function TimelineView({ day, onOpen, data }: { day: Day; onOpen: (id: string, f?: Focus) => void; data: Data }) {
  const el = useRef<HTMLDivElement>(null);
  const cube = useRef<ReturnType<typeof timeline> | null>(null);
  const cb = useRef(onOpen);
  cb.current = onOpen;
  useEffect(() => {
    cube.current = timeline(el.current!, { onOpen: (id, f) => cb.current(id, f) });
    const t = setInterval(() => cube.current?.tick(), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    cube.current?.update(day);
  }, [day]);
  return (
    <>
      <section className="box single">
        <h2>Floor</h2>
        <div ref={el} />
      </section>
      <details className="more">
        <summary>Plans and limits</summary>
        <Capacity onOpen={(id) => onOpen(id)} data={data} />
      </details>
      <details className="more">
        <summary>Landing queue</summary>
        <Landing notify={() => {}} data={data} />
      </details>
    </>
  );
}

function Trials({ day, notify, data }: { day: Day; notify: Notify; data: Data }) {
  const [comparing, setComparing] = useState(true);
  if (data.live) {
    const c = data.cases?.find((x) => x.trials.length >= 2);
    return (
      <section className="box single">
        <h2>Trials</h2>
        {c ? (
          <TrialPair title={c.title} caseId={c.caseId} a={c.trials[0] as Trial} b={c.trials[1] as Trial} notify={notify} />
        ) : (
          <p className="run-quiet">No trials yet. When a case has run under two workflow versions, the two runs are compared here.</p>
        )}
      </section>
    );
  }
  return (
    <section className="box single">
      <h2>Trials</h2>
      {day.experiment ? (
        <p className="run-quiet">
          🧪 {day.experiment.name}: {day.experiment.text}. Pick two runs of the same case to compare them.
        </p>
      ) : (
        <p className="run-quiet">No experiments yet. A workflow version that runs as an experiment shows here, arm against arm.</p>
      )}
      {comparing && <CompareView onClose={() => setComparing(false)} notify={notify} />}
      {!comparing && (
        <button type="button" className="btn" onClick={() => setComparing(true)}>
          Show the comparison
        </button>
      )}
    </section>
  );
}

function TrialPair({ title, caseId, a, b, notify }: { title: string; caseId: string; a: Trial; b: Trial; notify: Notify }) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let data: Compare = { caseId, title, a, b, diffs: makeDiffs(a, b) };
    const c = compare(el.current!, data, {
      onPick: (id) => {
        data = { ...data, winner: id === "" ? undefined : id === a.id ? "a" : "b" };
        c.update(data);
      },
      onOpen: (id) => notify(`Run ${id}`),
    });
  }, [caseId, a.id, b.id]);
  return <div ref={el} />;
}

/** The views plus the drawer, which is the only place for one ticket's detail. */
function Workspace({
  view,
  pick,
  notify,
  data,
  day,
  needs,
  landNeeds,
  onWarning,
  onAnswer,
  goto,
}: {
  view: string;
  pick?: string;
  notify: Notify;
  data: Data;
  day: Day;
  needs: HoldQuestion[];
  landNeeds: (HoldQuestion & { url?: string })[];
  onAnswer: (q: HoldQuestion, a: string) => void;
  goto: (v: string) => void;
} & WarnApi) {
  const [selected, setSelected] = useState<RunCard | undefined>();
  const [run, setRun] = useState<RunLine | undefined>();
  const [focus, setFocus] = useState<string>();
  const [tab, setTab] = useState("work");
  const [open, setOpen] = useState(false);
  const [lastSeen, setLastSeen] = useState(0);
  const ctl = (c: RunControl) => notify(`Sent: ${c.kind} ${c.ticket}${"text" in c ? ` "${c.text}"` : ""}. The runner does not take it yet.`);
  const [width, setWidth] = useState(() => Number(localStorage.getItem("yose-drawer")) || 0);
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", esc);
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => {
      window.removeEventListener("keydown", esc);
      clearInterval(t);
    };
  }, []);
  function drag(e: React.PointerEvent) {
    e.preventDefault();
    const move = (m: PointerEvent) => {
      const w = Math.min(720, Math.max(420, window.innerWidth - m.clientX - 12));
      setWidth(w);
      localStorage.setItem("yose-drawer", String(w));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }
  /** Opening a ticket: remember when it was last looked at (for the "new since" divider), then count it as seen. */
  function openRun(id: string, f?: Focus) {
    const r = day.runs.find((x) => x.id === id || x.ticket.id === id);
    const c = data.live ? (data.cards.find((x) => x.id === id || x.id === r?.id) ?? (r && cardFromRun(r))) : r && cardFromRun(r);
    if (!c) return;
    setLastSeen(seen.get(c.id));
    seen.mark(c.id, Date.now() / 1000);
    setSelected(c);
    setRun(r);
    setFocus(f?.warning);
    setTab(f?.stage ? "exec" : "work");
    setOpen(true);
  }
  useEffect(() => {
    if (pick) openRun(pick);
  }, [pick]);
  const warnings = day.warnings;
  const wrapped = { ...{ onWarning } };
  return (
    <div className="split" data-open={open} style={width ? ({ "--drawer": `${width}px` } as React.CSSProperties) : undefined}>
      <div className="main">
        {view === "briefing" && landNeeds.length > 0 && (
          <section className="box single land-needs">
            <h2>Waiting for you on GitHub</h2>
            {landNeeds.map((q) => (
              <div key={q.id} className="land-need">
                👀 {q.prompt}{" "}
                {q.url && (
                  <a href={q.url} target="_blank" rel="noopener noreferrer">
                    Open the pull request →
                  </a>
                )}
              </div>
            ))}
          </section>
        )}
        {view === "briefing" && (
          <BriefingView day={day} needs={needs} onOpen={openRun} onAnswer={onAnswer} goto={goto} notify={notify} live={data.live} {...wrapped} />
        )}
        {view === "floor" && <TimelineView day={day} onOpen={openRun} data={data} />}
        {view === "trials" && <Trials day={day} notify={notify} data={data} />}
      </div>
      {open && <button type="button" className="scrim" aria-label="close the drawer" tabIndex={-1} onClick={() => setOpen(false)} />}
      {open && selected && (
        <section className="box drawer">
          <hr
            className="grip"
            aria-orientation="vertical"
            onPointerDown={drag}
            onDoubleClick={() => {
              setWidth(0);
              localStorage.removeItem("yose-drawer");
            }}
            title="drag to resize, double-click to reset"
          />
          <h2>
            {selected.id} <span className="ttl">{selected.title}</span>
            <span className="grow" />
            {(selected.lane === "run" || selected.lane === "gate" || selected.lane === "hold") && (
              <TicketMenu
                card={selected}
                onControl={(c) =>
                  data.live && (c.kind === "stop" || c.kind === "retry") ? void sendIntent({ run: c.ticket, kind: c.kind }).then(notify) : ctl(c)
                }
                onCompare={
                  data.live
                    ? undefined
                    : () => {
                        setOpen(false);
                        goto("trials");
                      }
                }
                serverMode={data.live}
              />
            )}
            <button type="button" className="btn" onClick={() => setOpen(false)} aria-label="close">
              ✕
            </button>
          </h2>
          {run && <RunHeader run={run} warnings={warnings} now={now} focus={focus} onWarning={onWarning} />}
          <div className={run && !data.live ? "lean" : undefined}>
            <TicketView
              key={selected.id}
              card={selected}
              tab={tab}
              onTab={setTab}
              newSince={lastSeen}
              live={data.live}
              ticketData={data.tickets[selected.id]}
              stageData={data.stages?.[selected.id]}
              blocked={data.runs?.[selected.id]?.health === "blocked"}
            />
          </div>
        </section>
      )}
    </div>
  );
}

/** The ticket's less common actions, behind one menu so the drawer stays calm. They send intents; nothing changes until the runner reports it. */
function TicketMenu({
  card,
  onControl,
  onCompare,
  serverMode,
}: {
  card: RunCard;
  onControl: (c: RunControl) => void;
  onCompare?: () => void;
  serverMode?: boolean;
}) {
  const [steer, setSteer] = useState("");
  const real = !!serverMode; // a real server takes only stop and retry; nothing else is offered
  const live = card.lane === "run" || card.lane === "gate" || card.lane === "hold";
  return (
    <details className="menu">
      <summary className="btn" aria-label="more actions">
        ⋯
      </summary>
      <div className="menu-pop">
        {live && !real && (
          <button type="button" className="btn" onClick={() => onControl({ kind: "park", ticket: card.id })} title="Pause this run and free its slot">
            Park
          </button>
        )}
        {live && (
          <button
            type="button"
            className="btn"
            onClick={() => {
              if (window.confirm(`Stop ${card.id}? The agent ends and the slot is released.`)) onControl({ kind: "stop", ticket: card.id });
            }}
          >
            Stop
          </button>
        )}
        {live && !real && (
          <input
            className="steer"
            value={steer}
            placeholder="Tell the agent…"
            aria-label="tell the agent"
            onChange={(e) => setSteer(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && steer.trim()) {
                onControl({ kind: "steer", ticket: card.id, text: steer.trim() });
                setSteer("");
              }
            }}
          />
        )}
        {onCompare && (
          <button type="button" className="btn" onClick={onCompare} title="Same ticket, two workflows, side by side">
            Compare trials
          </button>
        )}
      </div>
    </details>
  );
}

function CompareView({ onClose, notify }: { onClose: () => void; notify: Notify }) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let data: Compare = compareFixture;
    const c = compare(el.current!, data, {
      onPick: (id) => {
        data = { ...data, winner: id === "" ? undefined : id === data.a.id ? "a" : "b" };
        c.update(data);
        notify(id ? `Picked ${id}.` : "Pick undone.");
      },
      onOpen: (id) => notify(`Open run ${id}: not wired in the demo.`),
    });
  }, []);
  return (
    <>
      <div className="bar">
        <button type="button" className="btn" onClick={onClose}>
          ← back to the board
        </button>
      </div>
      <div ref={el} />
    </>
  );
}

function Landing({ notify, data }: { notify: Notify; data: Data }) {
  const el = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const shift = Date.now() / 1000 - landingNow(); // the fixture has its own clock; bring it to now
    const real = data.live ? data.landing : undefined;
    let state: LandingState = real ?? { ...landingFixture, items: landingFixture.items.map((i) => ({ ...i, since: i.since + shift })) };
    const l = landing(el.current!, {
      ...state,
      onApprove: (i) => {
        state = { ...state, items: state.items.map((x) => (x.pr === i.pr ? { ...x, state: "queued", position: 1, since: Date.now() / 1000 } : x)) };
        l.update(state);
        notify(`Approved #${i.pr} at ${i.head.slice(0, 7)}.`);
      },
      onHold: (i) => notify(`Kept #${i.pr} held.`),
      onUndo: (i) => {
        state = { ...state, items: state.items.map((x) => (x.pr === i.pr ? { ...x, state: "undone" } : x)) };
        l.update(state);
        notify(`Undo requested for #${i.pr}.`);
      },
      onOpen: (i) => {
        const u = (i as { url?: string }).url;
        if (u) window.open(u, "_blank", "noopener");
        else notify(`Open #${i.pr}: not wired in the demo.`);
      },
    });
    const t = setInterval(() => l.tick(), 1000);
    return () => clearInterval(t);
  }, [data.live, JSON.stringify(data.landing?.items.map((i) => i.pr + i.state))]);
  return (
    <section className="box single">
      <h2>Landing</h2>
      <div ref={el} />
    </section>
  );
}

function Capacity({ onOpen, data }: { onOpen: (id: string) => void; data: Data }) {
  const el = useRef<HTMLDivElement>(null);
  const c = useRef<ReturnType<typeof capacity> | null>(null);
  useEffect(() => {
    el.current!.replaceChildren();
    c.current = capacity(el.current!, data.lanes, { onTicket: onOpen, waitingRuns: data.live ? (data.waitingRuns ?? []) : waitingRuns });
  }, [data.waitingRuns?.length, data.live]);
  useEffect(() => {
    c.current?.update(data.lanes);
  }, [data]);
  return (
    <section className="box single">
      <h2>Plans</h2>
      <div ref={el} />
    </section>
  );
}

export function App() {
  const [top, setTop] = useState("briefing");
  const [pick, setPick] = useState<string>();
  const _open = (id: string) => {
    setPick(id);
  };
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
  const [toast, setToast] = useState("");
  const notify: Notify = (t) => {
    setToast(t);
    window.setTimeout(() => setToast(""), 4000);
  };

  // The sample day lives here; with a server the day is built from its snapshot.
  const [demo, _setDemo] = useState<Day>(() => sampleDay(Date.now() / 1000));
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [dismissed, setDismissed] = useState<Record<string, Warning["dismissed"]>>({});
  const base = data.live ? dayFromSnapshot(data, Date.now() / 1000) : demo;
  const day: Day = { ...base, warnings: base.warnings.map((w) => (dismissed[w.id] ? { ...w, dismissed: dismissed[w.id] } : w)) };
  const sampleQuestions = data.live
    ? data.questions
    : [
        { id: "q-641", run: "shf-641", prompt: "Filter by status only, or by status and label?", options: ["Status only", "Both"], since: demo.now - 42 * 60 },
        ...data.questions.slice(1),
      ];
  const needs = needsYou(
    sampleQuestions.map((q) => (answers[q.id] ? { ...q, answer: answers[q.id] } : q)),
    data.live ? data.needRuns : [],
    Date.now() / 1000,
  ).filter((q) => q.kind !== "stuck" && !q.id.startsWith("land-"));
  const off = rankWarnings(day.warnings).length;
  const landNeeds = data.questions.filter((q) => q.id.startsWith("land-")) as (HoldQuestion & { url?: string })[];

  function onAnswer(q: HoldQuestion, answer: string) {
    if (data.live) {
      void sendIntent({ run: q.run, kind: q.kind === "gate" ? "approve" : "answer", question: q.id, value: answer }).then(notify);
      return;
    }
    setAnswers((a) => ({ ...a, [q.id]: answer }));
    notify(`Answered "${answer}". Sample data: nothing was sent.`);
  }
  function onWarning(w: Warning, verdict: "expected" | "real", action?: WarningAction) {
    const mark = { at: Date.now() / 1000, value: w.value, verdict };
    setDismissed((d) => ({ ...d, [w.id]: mark }));
    if (verdict === "expected") {
      if (data.live) void sendIntent({ run: w.run ?? "", kind: "dismiss_warning", id: w.id });
      return;
    }
    if (data.live && action)
      void sendIntent({ run: w.run ?? "", kind: action === "stop" ? "stop" : action === "retry" ? "retry" : "confirm_warning", id: w.id, action }).then(notify);
    else notify(`Sent: ${action ?? "confirm"}${w.run ? ` ${w.run}` : ""}. Sample data: nothing happened.`);
  }
  return (
    <>
      <header>
        Yose factory
        <Alive data={data} day={day} />
        <span className="hdr-counts">
          <button type="button" className="btn need" onClick={() => setTop("briefing")} title="Things waiting for you">
            🙋 {needs.length} need you
          </button>
          <button type="button" className="btn off" onClick={() => setTop("briefing")} title="Runs that may be wasting time or tokens">
            👀 {off} look off
          </button>
          <span className="hdr-spend" title="Spent today · fresh tokens">
            {day.today.costUsd === null ? "" : `$${day.today.costUsd.toFixed(2)}`}
            {day.today.freshTokens
              ? ` · ${day.today.freshTokens >= 1e6 ? `${(day.today.freshTokens / 1e6).toFixed(1)}M` : `${Math.round(day.today.freshTokens / 1e3)}k`}`
              : ""}
          </span>
        </span>
      </header>
      <Tabs.Root className="tabs" value={top} onValueChange={(v) => setTop(String(v))}>
        <Tabs.List className="tablist">
          <Tabs.Tab className="tab" value="briefing">
            🏠 Briefing
          </Tabs.Tab>
          <Tabs.Tab className="tab" value="floor">
            🏭 Floor
          </Tabs.Tab>
          <Tabs.Tab className="tab" value="trials">
            🧪 Trials
          </Tabs.Tab>
        </Tabs.List>
        <Workspace
          view={top}
          pick={pick}
          notify={notify}
          data={data}
          day={day}
          needs={needs}
          landNeeds={landNeeds}
          onWarning={onWarning}
          onAnswer={onAnswer}
          goto={setTop}
        />
      </Tabs.Root>
      {toast && (
        <div className="toast" role="status">
          {toast}
        </div>
      )}
    </>
  );
}
