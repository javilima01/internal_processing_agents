import type {
  AgentInfo,
  AgentRun,
  EmailMessage,
  MailroomApi,
  SendEmailInput,
  SendEmailResult,
  StreamHandlers,
} from "../types";
import { LIVE_STORAGE_KEY } from "../config";
import { newId, nowIso } from "../lib/id";
import { applyRunEvent, sortRuns } from "../lib/runStore";
import { isTerminalStatus } from "../lib/status";
import { API_BASE_URL, endpoints } from "./endpoints";
import {
  buildAgentRun,
  isRecord,
  parseAgentList,
  parseBackendRun,
  type BackendRunSnapshot,
} from "./normalize";

export class ApiError extends Error {
  readonly status?: number;

  constructor(message: string, status?: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function parseBody(text: string): unknown {
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

function extractErrorMessage(payload: unknown, status: number): string {
  if (isRecord(payload)) {
    const detail = payload.detail ?? payload.error ?? payload.message;
    if (typeof detail === "string" && detail.trim()) return detail.trim();
    if (Array.isArray(detail)) {
      const parts = detail
        .map((item) => {
          if (typeof item === "string") return item;
          if (isRecord(item)) {
            const location = Array.isArray(item.loc) ? item.loc.join(".") : "";
            const message = typeof item.msg === "string" ? item.msg : "";
            return [location, message].filter(Boolean).join(": ");
          }
          return "";
        })
        .filter(Boolean);
      if (parts.length) return parts.join("; ");
    }
  }
  if (typeof payload === "string" && payload.trim()) {
    return payload.trim().slice(0, 300);
  }
  return `Request failed (${status}).`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...init?.headers,
      },
      signal: init?.signal ?? AbortSignal.timeout(60_000),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "TimeoutError") {
      throw new ApiError("The backend took too long to respond.");
    }
    throw new ApiError("Could not reach the backend.");
  }

  const text = await response.text();
  const payload = parseBody(text);

  if (!response.ok) {
    throw new ApiError(
      extractErrorMessage(payload, response.status),
      response.status,
    );
  }
  return payload as T;
}

function emptyEmail(at: string): EmailMessage {
  return {
    id: newId("mail"),
    from: "unknown@sender",
    to: "agent@5uai.example",
    subject: "(no subject)",
    body: "",
    createdAt: at,
  };
}

function isCachedRun(value: unknown): value is AgentRun {
  return (
    isRecord(value) &&
    typeof value.id === "string" &&
    typeof value.agent === "string" &&
    typeof value.status === "string" &&
    typeof value.createdAt === "string" &&
    typeof value.updatedAt === "string" &&
    isRecord(value.email) &&
    Array.isArray(value.events)
  );
}

function loadCachedRuns(): AgentRun[] {
  try {
    const raw = window.localStorage.getItem(LIVE_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return sortRuns(parsed.filter(isCachedRun));
  } catch {
    return [];
  }
}

function emailToAgentMessage(input: SendEmailInput): string {
  const subject = input.subject.trim() || "(no subject)";
  return [
    "You received this email in the internal support inbox.",
    `From: ${input.from}`,
    `To: ${input.to}`,
    `Subject: ${subject}`,
    "",
    input.body.trim(),
  ].join("\n");
}

/**
 * Live client for the FastAPI control plane.
 *
 * The backend is task-oriented (start an agent, poll its status, stop or
 * redirect it) and keeps runs in memory without a list endpoint. The console
 * therefore caches the email envelopes locally and polls each active run.
 */
class BackendApi implements MailroomApi {
  private runs: AgentRun[] = loadCachedRuns();

  async listAgents(): Promise<AgentInfo[]> {
    const raw = await request<unknown>(endpoints.agents);
    return parseAgentList(raw);
  }

  async listRuns(): Promise<AgentRun[]> {
    return sortRuns(this.runs);
  }

  async getRun(runId: string): Promise<AgentRun> {
    const existing = this.find(runId);
    try {
      const snapshot = await this.fetchSnapshot(runId);
      return this.record(snapshot, existing?.email);
    } catch (error) {
      if (error instanceof ApiError && error.status === 404 && existing) {
        if (isTerminalStatus(existing.status)) return existing;
        return this.markUnavailable(existing);
      }
      throw error;
    }
  }

  async sendEmail(input: SendEmailInput): Promise<SendEmailResult> {
    const agent = input.agent.trim();
    if (!agent) {
      throw new ApiError("Choose an agent before sending the email.", 400);
    }

    const raw = await request<unknown>(endpoints.start(agent), {
      method: "POST",
      body: JSON.stringify({
        parameters: { message: emailToAgentMessage(input) },
      }),
    });
    const snapshot = parseBackendRun(raw);
    const email: EmailMessage = {
      id: newId("mail"),
      from: input.from.trim() || "you@5uai.example",
      to: input.to.trim() || "agent@5uai.example",
      subject: input.subject.trim() || "(no subject)",
      body: input.body.trim(),
      createdAt: snapshot.createdAt || nowIso(),
    };
    const run = this.record(snapshot, email);
    return { email: run.email, run };
  }

  async stopRun(runId: string): Promise<AgentRun> {
    const raw = await request<unknown>(endpoints.stop(runId), {
      method: "POST",
    });
    return this.record(parseBackendRun(raw));
  }

  async redirectRun(runId: string, message: string): Promise<AgentRun> {
    const raw = await request<unknown>(endpoints.redirect(runId), {
      method: "POST",
      body: JSON.stringify({ instruction: message }),
    });
    return this.record(parseBackendRun(raw));
  }

  /**
   * The backend has no event stream. Polling is presented through the same
   * subscription interface used by the demo simulation.
   */
  subscribe(runId: string, handlers: StreamHandlers): () => void {
    let stopped = false;
    let inFlight = false;
    let opened = false;
    let timer: number | undefined;

    const stopTimer = () => {
      if (timer !== undefined) {
        window.clearInterval(timer);
        timer = undefined;
      }
    };

    const tick = async () => {
      if (stopped || inFlight) return;
      inFlight = true;
      try {
        const existing = this.find(runId);
        const snapshot = await this.fetchSnapshot(runId);
        const run = this.record(
          snapshot,
          existing?.email ?? emptyEmail(snapshot.createdAt),
        );
        if (stopped) return;
        if (!opened) {
          opened = true;
          handlers.onOpen?.();
        }
        handlers.onSnapshot?.(run);
        if (isTerminalStatus(run.status)) stopTimer();
      } catch (error) {
        if (stopped) return;
        if (error instanceof ApiError && error.status === 404) {
          const existing = this.find(runId);
          if (existing) {
            handlers.onSnapshot?.(this.markUnavailable(existing));
          }
          stopTimer();
          return;
        }
        handlers.onError?.();
      } finally {
        inFlight = false;
      }
    };

    timer = window.setInterval(() => void tick(), 1200);
    void tick();

    return () => {
      stopped = true;
      stopTimer();
    };
  }

  private find(runId: string): AgentRun | undefined {
    return this.runs.find((run) => run.id === runId);
  }

  private async fetchSnapshot(runId: string): Promise<BackendRunSnapshot> {
    const raw = await request<unknown>(endpoints.status(runId));
    return parseBackendRun(raw);
  }

  private record(
    snapshot: BackendRunSnapshot,
    email?: EmailMessage,
  ): AgentRun {
    const existing = this.find(snapshot.id);
    const run = buildAgentRun(
      snapshot,
      existing?.email ?? email ?? emptyEmail(snapshot.createdAt),
      existing,
    );
    this.upsert(run);
    return run;
  }

  private markUnavailable(existing: AgentRun): AgentRun {
    const at = nowIso();
    let run = applyRunEvent(existing, {
      id: `local:${existing.id}:unavailable`,
      type: "error",
      at,
      message:
        "This run is no longer available on the backend. It may have restarted or lost its in-memory state.",
    });
    run = applyRunEvent(run, {
      id: `local:${existing.id}:unavailable-status`,
      type: "status",
      at,
      status: "error",
      detail: "Run unavailable",
    });
    this.upsert(run);
    return run;
  }

  private upsert(run: AgentRun): void {
    const index = this.runs.findIndex((item) => item.id === run.id);
    if (index >= 0) {
      this.runs[index] = run;
    } else {
      this.runs.push(run);
    }
    this.runs = sortRuns(this.runs);
    this.persist();
  }

  private persist(): void {
    try {
      window.localStorage.setItem(LIVE_STORAGE_KEY, JSON.stringify(this.runs));
    } catch {
      // The UI still works in-memory if storage is unavailable.
    }
  }
}

export function createHttpApi(): MailroomApi {
  return new BackendApi();
}
