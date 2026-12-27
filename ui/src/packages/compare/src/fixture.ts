import { type Compare, makeDiffs, type Trial } from "./index";

const a: Trial = {
  id: "run-41",
  n: 1,
  workflow: "Plan, change, verify",
  outcome: "landed",
  sec: 14 * 60,
  costUsd: 0.42,
  freshTokens: 182_000,
  failedCommands: 1,
  attempts: 1,
  filesChanged: 3,
  stages: [
    { name: "Plan", state: "ok", sec: 120 },
    { name: "Change", state: "ok", sec: 480 },
    { name: "Verify", state: "ok", sec: 240 },
  ],
};
const b: Trial = {
  id: "run-42",
  n: 2,
  workflow: "Change, verify",
  outcome: "failed",
  sec: 22 * 60,
  costUsd: 0.61,
  freshTokens: 310_400,
  failedCommands: 4,
  attempts: 3,
  filesChanged: 7,
  failedAt: "Verify",
  stages: [
    { name: "Change", state: "ok", sec: 600 },
    { name: "Verify", state: "retried", sec: 720 },
  ],
};

export const compareFixture: Compare = { caseId: "c-7f3a", title: "Fix retry backoff", a, b, diffs: makeDiffs(a, b) };
