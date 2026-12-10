import type { StatusEvent } from "../types";
import { clock } from "../lib/time";
import { StatusDot } from "./Status";

function primaryLabel(event: StatusEvent): string {
  switch (event.status) {
    case "running":
      return "Agent started working";
    case "waiting":
      return "Waiting for your guidance";
    case "stopped":
      return "Run stopped";
    case "completed":
      return "Run completed";
    case "error":
      return "Run failed";
    case "queued":
      return "Queued";
  }
}

export function StatusRow({ event }: { event: StatusEvent }) {
  return (
    <div className={`status-row is-${event.status}`}>
      <span className="status-rule" aria-hidden="true" />
      <span className="status-label">
        <StatusDot status={event.status} />
        <span>{primaryLabel(event)}</span>
        {event.detail ? (
          <span className="status-detail">· {event.detail}</span>
        ) : null}
        <span className="status-time">{clock(event.at)}</span>
      </span>
      <span className="status-rule" aria-hidden="true" />
    </div>
  );
}
