/**
 * What the owner can ask of a run from the UI. The UI only sends these intents; the local server carries them to the runner
 * (stop and retry are not wired there yet), and the run's state changes only when the runner reports it.
 */
export type RunControl =
  | { kind: "stop"; ticket: string }
  | { kind: "park"; ticket: string }
  | { kind: "resume"; ticket: string }
  | { kind: "retry"; ticket: string }
  | { kind: "steer"; ticket: string; text: string };

export interface ControlSink {
  send(control: RunControl): void;
}
