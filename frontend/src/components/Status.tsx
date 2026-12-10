import type { AgentStatus } from "../types";
import { STATUS_LABELS } from "../lib/status";

interface StatusProps {
  status: AgentStatus | "idle";
  className?: string;
}

export function StatusDot({ status, className }: StatusProps) {
  return (
    <span
      className={`status-dot is-${status} ${className ?? ""}`.trim()}
      aria-hidden="true"
    />
  );
}

export function StatusChip({ status, className }: StatusProps) {
  return (
    <span className={`status-chip is-${status} ${className ?? ""}`.trim()}>
      <span className="status-chip-dot" aria-hidden="true" />
      {STATUS_LABELS[status]}
    </span>
  );
}
