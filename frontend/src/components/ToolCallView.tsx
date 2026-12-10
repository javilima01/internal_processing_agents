import { useState } from "react";
import type { ToolCallEvent } from "../types";
import { clock, truncate } from "../lib/time";
import {
  CheckIcon,
  ChevronDownIcon,
  CloseIcon,
  WrenchIcon,
} from "./icons";

function previewArguments(args: Record<string, unknown>): string {
  const entries = Object.entries(args)
    .slice(0, 3)
    .map(([key, value]) => {
      const rendered =
        typeof value === "string" ? value : JSON.stringify(value);
      return `${key}: ${rendered}`;
    });
  return truncate(entries.join(" · "), 84) || "no arguments";
}

export function ToolCallView({ event }: { event: ToolCallEvent }) {
  const [open, setOpen] = useState(false);

  return (
    <div className={`tool-wrap ${open ? "is-open" : ""}`}>
      <button
        type="button"
        className="tool-card"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
      >
        <span className={`tool-state is-${event.state}`} aria-hidden="true">
          {event.state === "running" ? (
            <span className="spinner" />
          ) : event.state === "ok" ? (
            <CheckIcon size={12} strokeWidth={2.4} />
          ) : (
            <CloseIcon size={12} strokeWidth={2.4} />
          )}
        </span>
        <span className="tool-icon" aria-hidden="true">
          <WrenchIcon size={13} />
        </span>
        <span className="tool-name">{event.name}</span>
        <span className="tool-preview">{previewArguments(event.arguments)}</span>
        <span className="tool-time">{clock(event.at)}</span>
        <ChevronDownIcon
          size={14}
          className={`tool-chevron ${open ? "is-rotated" : ""}`}
        />
      </button>

      {open ? (
        <div className="tool-details">
          <div className="tool-detail-block">
            <span className="details-label">Arguments</span>
            <pre>{JSON.stringify(event.arguments, null, 2)}</pre>
          </div>
          {event.result !== undefined ? (
            <div className="tool-detail-block">
              <span className="details-label">Result</span>
              <pre>{event.result}</pre>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
