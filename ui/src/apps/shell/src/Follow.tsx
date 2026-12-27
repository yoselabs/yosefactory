import { type EventLine, RunFollow } from "@yose/contract";
import { status } from "@yose/status";
import "@yose/status/src/status.css";
import { transcript } from "@yose/transcript";
import "@yose/transcript/src/transcript.css";
import { useEffect, useRef, useState } from "react";

/**
 * Follows a run's event file as it grows: polls the local `follow` command for new lines (by byte offset), folds them into a
 * status and a transcript. Nothing here is sample data. Quiet and stuck thresholds come from the page's query (seconds).
 */
export function Follow() {
  const bar = useRef<HTMLDivElement>(null);
  const tr = useRef<HTMLDivElement>(null);
  const [info, setInfo] = useState("connecting…");

  useEffect(() => {
    const q = new URLSearchParams(location.search);
    const quietAfter = Number(q.get("quiet") ?? 60);
    const stuckAfter = Number(q.get("stuck") ?? 180);
    const run = new RunFollow(Date.now() / 1000);
    const tx = transcript(tr.current!, { focus: true });
    const sb = status(bar.current!, run.status, { quietAfter, stuckAfter });
    let offset = 0;
    let stop = false;

    async function poll(): Promise<void> {
      try {
        const r = await fetch(`events?offset=${offset}`);
        const j = (await r.json()) as { offset: number; lines: EventLine[]; name: string };
        offset = j.offset;
        setInfo(`${j.name} · ${offset} bytes read`);
        for (const l of j.lines) {
          for (const e of run.push(l)) tx.push(e);
        }
        if (j.lines.length) sb.update(run.status);
      } catch {
        setInfo("the follow command is not answering");
      }
      if (!stop) setTimeout(poll, 700);
    }
    void poll();
    const tick = setInterval(() => sb.tick(Date.now() / 1000), 1000);
    return () => {
      stop = true;
      clearInterval(tick);
      tx.clear();
    };
  }, []);

  return (
    <>
      <header>
        Yose factory · following a run <span className="mut">{info}</span>
      </header>
      <section className="box single follow">
        <div ref={bar} />
        <div ref={tr} />
      </section>
    </>
  );
}
