import type { AgentStatus } from "../types";

export const STATUS_LABELS: Record<AgentStatus | "idle", string> = {
  idle: "Idle",
  queued: "Queued",
  running: "Running",
  waiting: "Waiting",
  stopped: "Stopped",
  completed: "Completed",
  error: "Error",
};

const ACTIVE: ReadonlySet<AgentStatus> = new Set([
  "queued",
  "running",
  "waiting",
]);

const TERMINAL: ReadonlySet<AgentStatus> = new Set([
  "completed",
  "stopped",
  "error",
]);

export function isActiveStatus(status: AgentStatus): boolean {
  return ACTIVE.has(status);
}

export function isTerminalStatus(status: AgentStatus): boolean {
  return TERMINAL.has(status);
}
