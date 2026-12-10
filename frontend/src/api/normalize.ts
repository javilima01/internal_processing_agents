import type {
  AgentInfo,
  AgentMessageEvent,
  AgentRun,
  AgentStatus,
  EmailMessage,
  RunEvent,
  StatusEvent,
  ToolCallEvent,
} from "../types";
import { nowIso } from "../lib/id";

type RawRecord = Record<string, unknown>;

export function isRecord(value: unknown): value is RawRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function pickString(...values: unknown[]): string | undefined {
  for (const value of values) {
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return undefined;
}

function pickRecord(...values: unknown[]): RawRecord | undefined {
  for (const value of values) {
    if (isRecord(value)) return value;
  }
  return undefined;
}

function stringify(value: unknown): string | undefined {
  if (value === undefined || value === null) return undefined;
  if (typeof value === "string") return value;
  try {
    const text = JSON.stringify(value, null, 2);
    return text.length > 12_000 ? `${text.slice(0, 12_000)}…` : text;
  } catch {
    return String(value);
  }
}

function prettyToolResult(value: string | undefined): string | undefined {
  if (!value) return value;
  const text = value.trim();
  if (!text.startsWith("{") && !text.startsWith("[")) return value;
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return value;
  }
}

function contentToText(content: unknown): string {
  if (typeof content === "string") return content.trim();
  if (Array.isArray(content)) {
    return content
      .map((block) => {
        if (typeof block === "string") return block;
        if (isRecord(block)) {
          const text = pickString(block.text, block.content);
          if (text) return text;
        }
        return "";
      })
      .join("")
      .trim();
  }
  return "";
}

function messageRole(raw: RawRecord): string {
  const type = pickString(raw.type, raw.role, raw.message_type)?.toLowerCase();
  if (!type) return "";
  if (type === "ai" || type === "assistant" || type === "agent") return "assistant";
  if (type === "human" || type === "user") return "user";
  if (type === "tool" || type === "function") return "tool";
  if (type === "system" || type === "developer") return "system";
  return type;
}

const STATUS_ALIASES: Record<string, AgentStatus> = {
  pending: "queued",
  queued: "queued",
  created: "queued",
  running: "running",
  in_progress: "running",
  processing: "running",
  started: "running",
  waiting: "waiting",
  waiting_for_input: "waiting",
  paused: "waiting",
  completed: "completed",
  complete: "completed",
  done: "completed",
  succeeded: "completed",
  failed: "error",
  error: "error",
  stopped: "stopped",
  cancelled: "stopped",
  canceled: "stopped",
};

export function normalizeBackendStatus(value: unknown): AgentStatus | null {
  if (typeof value !== "string") return null;
  return STATUS_ALIASES[value.trim().toLowerCase()] ?? null;
}

export function parseAgentList(raw: unknown): AgentInfo[] {
  let items: unknown[] = [];
  if (Array.isArray(raw)) {
    items = raw;
  } else if (isRecord(raw)) {
    const candidate = raw.agents ?? raw.data ?? raw.items;
    if (Array.isArray(candidate)) items = candidate;
  }

  const seen = new Set<string>();
  const agents: AgentInfo[] = [];
  for (const item of items) {
    if (!isRecord(item)) continue;
    const name = pickString(item.name, item.agent, item.id);
    if (!name || seen.has(name)) continue;
    seen.add(name);
    agents.push({
      name,
      description: pickString(item.description) ?? null,
      source: pickString(item.source),
    });
  }
  return agents.sort((left, right) => left.name.localeCompare(right.name));
}

export interface BackendRedirect {
  instruction: string;
  requestedAt: string;
}

export interface BackendRunSnapshot {
  id: string;
  agent: string;
  status: AgentStatus;
  parameters: RawRecord;
  result: unknown;
  error: string | null;
  redirects: BackendRedirect[];
  createdAt: string;
  startedAt: string | null;
  finishedAt: string | null;
}

function unwrapRun(raw: unknown): RawRecord {
  if (!isRecord(raw)) return {};
  if (isRecord(raw.run)) return raw.run;
  return raw;
}

export function parseBackendRun(raw: unknown): BackendRunSnapshot {
  const record = unwrapRun(raw);
  const id = pickString(record.id, record.run_id, record.runId);
  if (!id) throw new Error("The backend returned a run without an id.");

  const redirects: BackendRedirect[] = [];
  if (Array.isArray(record.redirects)) {
    for (const item of record.redirects) {
      if (!isRecord(item)) continue;
      const instruction = pickString(item.instruction, item.message);
      if (!instruction) continue;
      redirects.push({
        instruction,
        requestedAt:
          pickString(item.requested_at, item.requestedAt, item.at) ?? nowIso(),
      });
    }
  }

  return {
    id,
    agent: pickString(record.agent, record.agent_name) ?? "agent",
    status: normalizeBackendStatus(record.status) ?? "queued",
    parameters: pickRecord(record.parameters) ?? {},
    result: record.result ?? null,
    error: pickString(record.error) ?? null,
    redirects,
    createdAt:
      pickString(record.created_at, record.createdAt) ?? nowIso(),
    startedAt: pickString(record.started_at, record.startedAt) ?? null,
    finishedAt: pickString(record.finished_at, record.finishedAt) ?? null,
  };
}

function parseToolCalls(raw: RawRecord): RawRecord[] {
  const direct = Array.isArray(raw.tool_calls) ? raw.tool_calls : [];
  const additional = isRecord(raw.additional_kwargs)
    ? raw.additional_kwargs.tool_calls
    : undefined;
  const extra = Array.isArray(additional) ? additional : [];

  const seen = new Set<string>();
  const calls: RawRecord[] = [];
  for (const item of [...direct, ...extra]) {
    if (!isRecord(item)) continue;
    const callId = pickString(
      item.id,
      item.call_id,
      item.tool_call_id,
    );
    const key =
      callId ??
      `${pickString(item.name, item.tool) ?? "tool"}:${JSON.stringify(
        item.args ?? item.arguments ?? {},
      )}`;
    if (seen.has(key)) continue;
    seen.add(key);
    calls.push(item);
  }
  return calls;
}

function toolCallDetails(
  call: RawRecord,
  index: number,
  runId: string,
): { callId: string; name: string; args: RawRecord } {
  const fn = isRecord(call.function) ? call.function : {};
  const callId =
    pickString(call.id, call.call_id, call.tool_call_id) ??
    `${runId}:call:${index}`;
  const name =
    pickString(call.name, fn.name, call.tool) ?? "tool";
  let args = pickRecord(call.args, call.arguments, fn.arguments);
  if (!args) {
    const rawArgs = fn.arguments;
    if (typeof rawArgs === "string") {
      try {
        const parsed: unknown = JSON.parse(rawArgs);
        if (isRecord(parsed)) args = parsed;
      } catch {
        // Keep empty args.
      }
    }
  }
  return { callId, name, args: args ?? {} };
}

/**
 * Turns a LangGraph result into console timeline events. It walks serialized
 * messages, pairs tool calls with their tool results, and falls back to the
 * agent's extracted text or a pretty-printed result for generic agents.
 */
export function resultToEvents(
  result: unknown,
  runId: string,
  at: string,
): RunEvent[] {
  const events: RunEvent[] = [];
  const seenTexts = new Set<string>();

  const pushMessage = (id: string, content: string) => {
    const cleaned = content.trim();
    if (!cleaned || seenTexts.has(cleaned)) return;
    seenTexts.add(cleaned);
    const event: AgentMessageEvent = {
      id,
      type: "agent_message",
      at,
      content: cleaned,
      streaming: false,
    };
    events.push(event);
  };

  if (typeof result === "string") {
    pushMessage(`srv:${runId}:result`, result);
    return events;
  }

  if (!isRecord(result)) {
    if (result != null) {
      pushMessage(
        `srv:${runId}:result`,
        stringify(result) ?? String(result),
      );
    }
    return events;
  }

  const messages = Array.isArray(result.messages) ? result.messages : [];

  // Collect tool results first so calls can render their output.
  const toolResults = new Map<string, string | undefined>();
  for (const message of messages) {
    if (!isRecord(message) || messageRole(message) !== "tool") continue;
    const callId = pickString(
      message.tool_call_id,
      message.toolCallId,
      message.call_id,
    );
    if (!callId) continue;
    toolResults.set(
      callId,
      prettyToolResult(contentToText(message.content) || undefined),
    );
  }

  let messageIndex = 0;
  let callIndex = 0;
  for (const message of messages) {
    if (!isRecord(message)) continue;
    const role = messageRole(message);
    if (role !== "assistant") continue;

    const rawMessageId = pickString(message.id, message.message_id);
    const messageId = rawMessageId
      ? `srv:${runId}:msg:${rawMessageId}`
      : `srv:${runId}:msg:${messageIndex}`;
    messageIndex += 1;

    const text = contentToText(message.content);
    if (text) pushMessage(messageId, text);

    for (const call of parseToolCalls(message)) {
      const details = toolCallDetails(call, callIndex, runId);
      callIndex += 1;
      const resultText = toolResults.get(details.callId);
      const event: ToolCallEvent = {
        id: `srv:${runId}:tool:${details.callId}`,
        type: "tool_call",
        at,
        callId: details.callId,
        name: details.name,
        arguments: details.args,
        state: "ok",
        result: resultText,
      };
      events.push(event);
    }
  }

  const finalText = pickString(result.text, result.final_answer, result.answer);
  if (finalText) {
    pushMessage(`srv:${runId}:result`, finalText);
  }

  if (events.length === 0) {
    if (result.result != null) {
      pushMessage(
        `srv:${runId}:result`,
        stringify(result.result) ?? String(result.result),
      );
    } else if (messages.length > 0) {
      pushMessage(
        `srv:${runId}:result`,
        "The agent completed the run without returning a text reply.",
      );
    } else {
      pushMessage(
        `srv:${runId}:result`,
        "The agent completed the run without returning a result.",
      );
    }
  }

  return events;
}

function statusEvent(
  id: string,
  at: string,
  status: AgentStatus,
  detail?: string,
): StatusEvent {
  return { id, type: "status", at, status, detail };
}

/**
 * Builds the console's run model (email + timeline) from the backend's
 * task-oriented run snapshot. The email itself only lives in this browser.
 */
export function buildAgentRun(
  snapshot: BackendRunSnapshot,
  email: EmailMessage,
  previous?: AgentRun,
): AgentRun {
  const events: RunEvent[] = [];
  const runId = snapshot.id;
  const finalAt =
    snapshot.finishedAt ?? snapshot.startedAt ?? snapshot.createdAt;

  if (snapshot.status === "queued") {
    events.push(
      statusEvent(
        `srv:${runId}:queued`,
        snapshot.createdAt,
        "queued",
        "Queued for the agent",
      ),
    );
  }

  if (snapshot.startedAt) {
    events.push(
      statusEvent(
        `srv:${runId}:started`,
        snapshot.startedAt,
        "running",
        snapshot.status === "running"
          ? "Working on the email"
          : "Agent processed the email",
      ),
    );
  }

  snapshot.redirects.forEach((redirect, index) => {
    events.push({
      id: `srv:${runId}:redirect:${index}`,
      type: "redirect",
      at: redirect.requestedAt,
      content: redirect.instruction,
    });
  });

  if (snapshot.status === "completed") {
    events.push(...resultToEvents(snapshot.result, runId, finalAt));
    events.push(
      statusEvent(
        `srv:${runId}:completed`,
        finalAt,
        "completed",
        "Run completed",
      ),
    );
  } else if (snapshot.status === "error") {
    const message = snapshot.error || "Agent run failed.";
    events.push({
      id: `srv:${runId}:error`,
      type: "error",
      at: finalAt,
      message,
    });
    events.push(
      statusEvent(
        `srv:${runId}:failed`,
        finalAt,
        "error",
        "Run failed",
      ),
    );
  } else if (snapshot.status === "stopped") {
    events.push(
      statusEvent(
        `srv:${runId}:stopped`,
        finalAt,
        "stopped",
        "Run stopped",
      ),
    );
  }

  return {
    id: runId,
    agent: snapshot.agent,
    email: previous?.email ?? email,
    status: snapshot.status,
    createdAt: snapshot.createdAt,
    updatedAt: finalAt,
    events,
  };
}

