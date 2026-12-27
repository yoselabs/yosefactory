import type { LandingState } from "./index";

/** Demo data; seconds are relative to NOW below. */
const NOW = 1_700_000_000;
export const landingNow = (): number => NOW;
export const landingFixture: LandingState = {
  enabled: true,
  target: "main",
  items: [
    { pr: 101, title: "Add retry cap to the gate", ticket: "T-101", head: "9f3e2a1c0d", state: "landing", since: NOW - 40 },
    { pr: 102, title: "Lease check on slot claim", ticket: "T-105", head: "1b2c3d4e5f", state: "queued", position: 1, since: NOW - 300 },
    { pr: 103, title: "Journal export tool", head: "aa11bb22cc", state: "queued", position: 2, since: NOW - 600 },
    {
      pr: 104,
      title: "Rename profile flag",
      ticket: "T-104",
      head: "c0ffee1234",
      state: "held",
      since: NOW - 720,
      reason: "moved",
      heldFor: ["touches runner config"],
    },
    {
      pr: 105,
      title: "Fix flaky pytest fixture",
      head: "deadbeef00",
      state: "sent_back",
      since: NOW - 1800,
      reason: "conflict",
      detail: "2 files: runner.py, gate.py",
    },
    { pr: 106, title: "Bump dependencies", head: "0123456789", state: "sent_back", since: NOW - 7200, reason: "red", detail: "3 tests failed in test_gate" },
    { pr: 99, title: "Cost strip over-budget mark", ticket: "T-99", head: "a1b2c3d4e5", state: "landed", since: NOW - 3600, landedSha: "a1b2c3d4e5f6" },
    { pr: 98, title: "Floor counts line", head: "f6e5d4c3b2", state: "landed", since: NOW - 9000, landedSha: "f6e5d4c3b2a1" },
    { pr: 97, title: "Hook up slot lease", head: "77aa88bb99", state: "undone", since: NOW - 12000, landedSha: "77aa88bb99cc" },
  ],
};
