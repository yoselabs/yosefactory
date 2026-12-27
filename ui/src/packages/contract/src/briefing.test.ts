import { describe, expect, it } from "vitest";
import { burnRatio, type RunLine, rankWarnings, reopened, sentence, trackDots, type Warning } from "./index";

const w = (o: Partial<Warning>): Warning => ({
  id: "a",
  kind: "burn",
  severity: "warn",
  scope: "run",
  run: "r1",
  since: 1,
  text: "",
  score: 1,
  evidence: [],
  actions: ["stop"],
  ...o,
});
const run: RunLine = {
  id: "r1",
  ticket: { id: "T-1", title: "x" },
  activeSec: 60,
  freshTokens: 400,
  costUsd: null,
  workflow: {
    name: "bugfix",
    version: 3,
    isDefault: true,
    stages: [
      { id: "repro", label: "Repro" },
      { id: "fix", label: "Fix" },
      { id: "gate", label: "Gate" },
    ],
  },
  position: { stop: "stage", stage: "fix", attempt: 2, since: 1, done: ["repro"] },
  baseline: { basis: "version", n: 5, run: { freshTokens: { p50: 200, p90: 300 } }, stages: {} },
};
describe("briefing model", () => {
  it("ranks bad first, one per run, with the folded count", () => {
    const r = rankWarnings([
      w({ id: "1", run: "a", severity: "warn", score: 9 }),
      w({ id: "2", run: "b", severity: "bad", score: 1 }),
      w({ id: "3", run: "a", kind: "slow", score: 2 }),
      w({ id: "4", run: "c", dismissed: { at: 1, verdict: "expected" } }),
    ]);
    expect(r.map((x) => x.w.id)).toEqual(["2", "1"]);
    expect(r[1]!.more).toBe(1);
  });
  it("brings a dismissed warning back when it grew 1.5x", () => {
    const d = w({ value: 100, dismissed: { at: 1, value: 100, verdict: "expected" } });
    expect(reopened(d, w({ value: 120 }))).toBe(false);
    expect(reopened(d, w({ value: 150 }))).toBe(true);
  });
  it("draws the track and the burn ratio", () => {
    expect(trackDots(run).map((d) => d.mark)).toEqual(["done", "now", "todo"]);
    expect(trackDots({ ...run, position: { ...run.position, stop: "answer" } })[1]!.wait).toBe("answer");
    expect(burnRatio(run)).toBe(2);
    expect(burnRatio({ ...run, baseline: undefined })).toBeNull();
  });
  it("leaves zero parts out and says all quiet", () => {
    expect(sentence({ running: 2, needs: 0, off: 0, waitingQuota: 0, queued: 1, landed: 0, sentBack: 0, costUsd: 1.5, freshTokens: 2e6 })).toBe(
      "2 running · 1 ⏳ · $1.50 · 2.0M · all quiet",
    );
  });
});
