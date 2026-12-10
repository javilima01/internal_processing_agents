import type {
  AgentMessageEvent,
  AgentRun,
  RunEvent,
  ToolCallEvent,
} from "../types";
import { isTerminalStatus } from "./status";

function latestTime(current: string, candidate: string): string {
  if (!candidate) return current;
  if (!current) return candidate;
  return candidate > current ? candidate : current;
}

function mergeToolCall(
  current: ToolCallEvent,
  incoming: ToolCallEvent,
): ToolCallEvent {
  const state =
    current.state !== "running" && incoming.state === "running"
      ? current.state
      : incoming.state;
  return {
    ...current,
    ...incoming,
    name:
      incoming.name && incoming.name !== "tool" ? incoming.name : current.name,
    arguments: { ...current.arguments, ...incoming.arguments },
    state,
    result: incoming.result ?? current.result,
  };
}

/**
 * Folds one stream event into a run. Handles tool result updates and
 * incremental message tokens, and is safe to call with replayed events.
 */
export function applyRunEvent(run: AgentRun, event: RunEvent): AgentRun {
  const updatedAt = latestTime(run.updatedAt, event.at);

  switch (event.type) {
    case "status": {
      if (run.events.some((item) => item.id === event.id)) return run;
      const events = isTerminalStatus(event.status)
        ? run.events.map((item) => {
            if (item.type === "agent_message" && item.streaming) {
              return { ...item, streaming: false };
            }
            if (
              item.type === "tool_call" &&
              item.state === "running" &&
              event.status !== "completed"
            ) {
              return {
                ...item,
                state: "error" as const,
                result: item.result ?? "Run ended before this tool finished.",
              };
            }
            return item;
          })
        : run.events;
      return {
        ...run,
        status: event.status,
        updatedAt,
        events: [...events, event],
      };
    }

    case "agent_message": {
      const index = run.events.findIndex((item) => item.id === event.id);
      const message: AgentMessageEvent = {
        ...event,
        streaming: Boolean(event.streaming) && !isTerminalStatus(run.status),
      };
      if (index >= 0) {
        const events = run.events.slice();
        events[index] = message;
        return { ...run, updatedAt, events };
      }
      return { ...run, updatedAt, events: [...run.events, message] };
    }

    case "agent_message_delta": {
      const index = run.events.findIndex(
        (item) => item.type === "agent_message" && item.id === event.messageId,
      );
      if (index >= 0) {
        const events = run.events.slice();
        const existing = events[index] as AgentMessageEvent;
        events[index] = {
          ...existing,
          content: existing.content + event.delta,
          streaming: !isTerminalStatus(run.status),
        };
        return { ...run, updatedAt, events };
      }
      const message: AgentMessageEvent = {
        id: event.messageId,
        type: "agent_message",
        at: event.at,
        content: event.delta,
        streaming: !isTerminalStatus(run.status),
      };
      return { ...run, updatedAt, events: [...run.events, message] };
    }

    case "tool_call": {
      const index = run.events.findIndex(
        (item) => item.type === "tool_call" && item.callId === event.callId,
      );
      if (index >= 0) {
        const events = run.events.slice();
        events[index] = mergeToolCall(events[index] as ToolCallEvent, event);
        return { ...run, updatedAt, events };
      }
      return { ...run, updatedAt, events: [...run.events, event] };
    }

    case "redirect":
    case "error": {
      if (run.events.some((item) => item.id === event.id)) return run;
      return { ...run, updatedAt, events: [...run.events, event] };
    }
  }
}

export function applyEventToRunList(
  runs: AgentRun[],
  runId: string,
  event: RunEvent,
): AgentRun[] {
  let found = false;
  const next = runs.map((run) => {
    if (run.id !== runId) return run;
    found = true;
    return applyRunEvent(run, event);
  });
  return found ? next : runs;
}

function hasRealEmail(email: AgentRun["email"]): boolean {
  return Boolean(
    email.body.trim() ||
      email.from.trim() ||
      email.to.trim() ||
      (email.subject && email.subject !== "(no subject)"),
  );
}

/** Merge a server snapshot into the local run without losing newer local events. */
export function mergeRun(
  current: AgentRun | undefined,
  incoming: AgentRun,
): AgentRun {
  if (!current) return incoming;

  const incomingTime = Date.parse(incoming.updatedAt);
  const currentTime = Date.parse(current.updatedAt);
  const stale =
    Number.isFinite(incomingTime) &&
    Number.isFinite(currentTime) &&
    incomingTime < currentTime;

  return {
    ...current,
    ...incoming,
    email: hasRealEmail(incoming.email) ? incoming.email : current.email,
    events:
      incoming.events.length > 0 && !stale ? incoming.events : current.events,
    status: stale ? current.status : incoming.status,
    createdAt: current.createdAt || incoming.createdAt,
    updatedAt: stale ? current.updatedAt : incoming.updatedAt,
  };
}

export function sortRuns(runs: AgentRun[]): AgentRun[] {
  return [...runs].sort((a, b) => {
    const left = Date.parse(b.createdAt) || 0;
    const right = Date.parse(a.createdAt) || 0;
    return left - right;
  });
}

export function mergeRunLists(current: AgentRun[], incoming: AgentRun[]): AgentRun[] {
  const byId = new Map(current.map((run) => [run.id, run]));
  for (const run of incoming) {
    byId.set(run.id, mergeRun(byId.get(run.id), run));
  }
  return sortRuns([...byId.values()]);
}
