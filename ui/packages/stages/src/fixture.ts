import type { Stage } from "./index";

export const stagesFixture: Stage[] = [
  { id: "reproduce", label: "Reproduce", state: "done", attempts: 1, ms: 72000, cost: 0.18 },
  { id: "proof", label: "Proof", state: "done", attempts: 1, ms: 41000, cost: 0.09, proof: { before: true, after: null } },
  { id: "fix", label: "Fix", state: "running", attempts: 2, ms: 193000, cost: 0.74, note: "retrying after a failed check" },
  { id: "check", label: "Check", state: "pending", attempts: 0 },
  { id: "publish", label: "Publish", state: "pending", attempts: 0 },
];

export const failedFixture: Stage[] = [
  { id: "reproduce", label: "Reproduce", state: "done", attempts: 1, ms: 72000, cost: 0.18 },
  { id: "proof", label: "Proof", state: "done", attempts: 1, ms: 41000, cost: 0.09, proof: { before: true, after: true } },
  { id: "fix", label: "Fix", state: "done", attempts: 2, ms: 310000, cost: 1.12 },
  { id: "check", label: "Check", state: "failed", attempts: 1, ms: 8000, note: "arch: required check skipped" },
  { id: "publish", label: "Publish", state: "pending", attempts: 0 },
];
