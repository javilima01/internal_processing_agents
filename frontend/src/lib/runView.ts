import type { AgentRun } from "../types";
import { isActiveStatus, STATUS_LABELS } from "./status";
import { truncate } from "./time";

/** A human-readable sentence about what the agent is doing right now. */
export function currentActivity(run: AgentRun | null): string {
  if (!run) return "Ready for the next email.";
  if (!isActiveStatus(run.status)) {
    const lastStatus = [...run.events]
      .reverse()
      .find((event) => event.type === "status");
    if (lastStatus?.type === "status" && lastStatus.detail) {
      return lastStatus.detail;
    }
    return STATUS_LABELS[run.status];
  }

  for (let index = run.events.length - 1; index >= 0; index -= 1) {
    const event = run.events[index];
    switch (event.type) {
      case "tool_call":
        return event.state === "running"
          ? `Calling ${event.name}…`
          : "Reviewing the tool output…";
      case "agent_message":
        return event.streaming ? "Writing a reply…" : "Thinking…";
      case "redirect":
        return "Applying your redirect…";
      case "status":
        return event.detail || STATUS_LABELS[event.status];
      case "error":
        return "Handling an error…";
      default:
        break;
    }
  }
  return "Waiting to start…";
}

/** One-liner for the conversation list. */
export function summarizeRun(run: AgentRun): string {
  for (let index = run.events.length - 1; index >= 0; index -= 1) {
    const event = run.events[index];
    switch (event.type) {
      case "agent_message":
        if (event.content.trim()) return truncate(event.content, 96);
        break;
      case "redirect":
        return `You: ${truncate(event.content, 80)}`;
      case "tool_call":
        return event.state === "running"
          ? `Calling ${event.name}…`
          : `Used ${event.name}`;
      case "error":
        return truncate(event.message, 96);
      case "status":
        if (event.status === "waiting") return "Waiting for your guidance";
        if (event.status === "stopped") return "Run stopped";
        if (event.status === "error") return "Run failed";
        break;
      default:
        break;
    }
  }
  return run.email.body ? truncate(run.email.body, 96) : "No activity yet";
}
