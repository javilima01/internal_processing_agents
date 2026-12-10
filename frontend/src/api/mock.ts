import type {
  AgentInfo,
  AgentMessageEvent,
  AgentRun,
  AgentStatus,
  EmailMessage,
  MailroomApi,
  RedirectEvent,
  RunEvent,
  SendEmailInput,
  SendEmailResult,
  StatusEvent,
  StreamHandlers,
  ToolCallEvent,
} from "../types";
import { DEMO_STORAGE_KEY } from "../config";
import { newId, nowIso } from "../lib/id";
import { applyRunEvent, sortRuns } from "../lib/runStore";
import { isActiveStatus } from "../lib/status";
import { truncate } from "../lib/time";
import { FALLBACK_AGENTS } from "./agents";
import { planScenario, seedRuns } from "./demoData";
import { isRecord } from "./normalize";

function statusEvent(status: AgentStatus, detail?: string): StatusEvent {
  return {
    id: newId("evt"),
    type: "status",
    at: nowIso(),
    status,
    detail,
  };
}

function agentMessage(content: string): AgentMessageEvent {
  return {
    id: newId("evt"),
    type: "agent_message",
    at: nowIso(),
    content,
    streaming: false,
  };
}

function toolEvent(
  callId: string,
  name: string,
  args: Record<string, unknown>,
  state: ToolCallEvent["state"],
  result?: string,
): ToolCallEvent {
  return {
    id: newId("evt"),
    type: "tool_call",
    at: nowIso(),
    callId,
    name,
    arguments: args,
    state,
    result,
  };
}

/** Replays the event log so snapshots contain folded messages, not raw deltas. */
export function materializeRun(run: AgentRun): AgentRun {
  let folded: AgentRun = { ...run, events: [] };
  for (const event of run.events) {
    folded = applyRunEvent(folded, event);
  }
  return {
    ...folded,
    id: run.id,
    agent: run.agent || "default",
    email: run.email,
    status: run.status,
    createdAt: run.createdAt,
    updatedAt: run.updatedAt,
  };
}

const sleep = (ms: number) =>
  new Promise<void>((resolve) => window.setTimeout(resolve, ms));

/**
 * Browser-side simulation of the FastAPI agent service. Implements exactly the
 * same interface, including per-run SSE-style streams, so the UI can be
 * developed and demoed without the backend.
 */
class DemoApi implements MailroomApi {
  private runs: AgentRun[];
  private subscribers = new Map<string, Set<(event: RunEvent) => void>>();

  constructor() {
    this.runs = this.loadRuns();
  }

  async listAgents(): Promise<AgentInfo[]> {
    return FALLBACK_AGENTS;
  }

  async listRuns(): Promise<AgentRun[]> {
    return sortRuns(this.runs.map(materializeRun));
  }

  async getRun(runId: string): Promise<AgentRun> {
    return this.materialized(runId);
  }

  async sendEmail(input: SendEmailInput): Promise<SendEmailResult> {
    const createdAt = nowIso();
    const email: EmailMessage = {
      id: newId("mail"),
      from: input.from.trim() || "you@5uai.example",
      to: input.to.trim() || "agent@5uai.example",
      subject: input.subject.trim() || "(no subject)",
      body: input.body.trim(),
      createdAt,
    };
    const run: AgentRun = {
      id: newId("run"),
      agent: input.agent.trim() || "default",
      email,
      status: "queued",
      createdAt,
      updatedAt: createdAt,
      events: [statusEvent("queued", "Queued for the agent")],
    };
    this.runs.unshift(run);
    this.persist();
    this.schedule(run.id, 380, () => this.runScenario(run.id));
    return { email, run: materializeRun(run) };
  }

  async stopRun(runId: string): Promise<AgentRun> {
    const run = this.find(runId);
    if (!run) throw new Error("Run not found.");
    if (isActiveStatus(run.status)) {
      this.emit(runId, statusEvent("stopped", "Stopped by you"));
    }
    return this.materialized(runId);
  }

  async redirectRun(runId: string, message: string): Promise<AgentRun> {
    const run = this.find(runId);
    if (!run) throw new Error("Run not found.");
    if (!isActiveStatus(run.status)) {
      throw new Error("This run has already finished.");
    }
    const clean = message.trim();
    if (!clean) throw new Error("A redirect message is required.");

    const redirect: RedirectEvent = {
      id: newId("evt"),
      type: "redirect",
      at: nowIso(),
      content: clean,
    };
    this.emit(runId, redirect);

    if (run.status === "waiting") {
      this.emit(runId, statusEvent("running", "Resuming with your guidance"));
      this.schedule(runId, 550, async () => {
        this.emit(
          runId,
          agentMessage("Thanks — I'll continue with those instructions."),
        );
        await sleep(700);
        if (!this.isLive(runId)) return;
        await this.streamFinal(
          runId,
          "Done — I applied your guidance and wrapped up this run. Let me know if you want me to take another pass.",
        );
        if (!this.isLive(runId)) return;
        this.emit(runId, statusEvent("completed", "Reply sent"));
      });
    } else {
      this.schedule(runId, 520, () => {
        this.emit(
          runId,
          agentMessage(`Noted — I'll adjust course: “${truncate(clean, 110)}”`),
        );
      });
    }

    return this.materialized(runId);
  }

  subscribe(runId: string, handlers: StreamHandlers): () => void {
    const listeners =
      this.subscribers.get(runId) ??
      new Set<(event: RunEvent) => void>();
    listeners.add(handlers.onEvent);
    this.subscribers.set(runId, listeners);

    const openTimer = window.setTimeout(() => {
      if (listeners.has(handlers.onEvent)) handlers.onOpen?.();
    }, 0);

    return () => {
      window.clearTimeout(openTimer);
      listeners.delete(handlers.onEvent);
      if (listeners.size === 0) this.subscribers.delete(runId);
    };
  }

  private find(runId: string): AgentRun | undefined {
    return this.runs.find((run) => run.id === runId);
  }

  private materialized(runId: string): AgentRun {
    const run = this.find(runId);
    if (!run) throw new Error("Run not found.");
    return materializeRun(run);
  }

  private isLive(runId: string): boolean {
    const run = this.find(runId);
    return Boolean(run && isActiveStatus(run.status));
  }

  private emit(runId: string, event: RunEvent): void {
    const run = this.find(runId);
    if (!run) return;
    if (event.type === "status") run.status = event.status;
    run.events.push(event);
    if (event.at > run.updatedAt) run.updatedAt = event.at;
    this.persist();

    const listeners = this.subscribers.get(runId);
    if (!listeners) return;
    for (const listener of [...listeners]) {
      try {
        listener(event);
      } catch {
        // A subscriber must never break the simulation.
      }
    }
  }

  private schedule(
    runId: string,
    ms: number,
    action: () => void | Promise<void>,
  ): void {
    window.setTimeout(() => {
      if (!this.isLive(runId)) return;
      void Promise.resolve().then(action).catch(() => {});
    }, ms);
  }

  private wait(runId: string, ms: number): Promise<boolean> {
    return new Promise((resolve) => {
      window.setTimeout(() => resolve(this.isLive(runId)), ms);
    });
  }

  private async runScenario(runId: string): Promise<void> {
    const run = this.find(runId);
    if (!run) return;
    const scenario = planScenario(run.email, run.agent);

    if (!(await this.wait(runId, 420))) return;
    this.emit(runId, statusEvent("running", "Reading the email"));

    if (!(await this.wait(runId, 680))) return;
    this.emit(runId, agentMessage(scenario.intro));

    if (!(await this.wait(runId, 680))) return;
    const callId = newId("call");
    this.emit(
      runId,
      toolEvent(callId, scenario.toolName, scenario.toolArgs, "running"),
    );

    if (!(await this.wait(runId, 1350))) return;
    this.emit(
      runId,
      toolEvent(
        callId,
        scenario.toolName,
        scenario.toolArgs,
        "ok",
        scenario.toolResult,
      ),
    );

    if (!(await this.wait(runId, 680))) return;
    if (scenario.bridge) {
      this.emit(runId, agentMessage(scenario.bridge));
      if (!(await this.wait(runId, 560))) return;
    }

    await this.streamFinal(runId, scenario.final);
    if (!(await this.wait(runId, 350))) return;
    this.emit(runId, statusEvent("completed", "Reply sent"));
  }

  private async streamFinal(runId: string, text: string): Promise<void> {
    const messageId = newId("msg");
    const words = text.split(/\s+/).filter(Boolean);
    let first = true;

    for (let index = 0; index < words.length; index += 3) {
      if (!this.isLive(runId)) return;
      const chunk = words.slice(index, index + 3).join(" ");
      this.emit(runId, {
        id: newId("evt"),
        type: "agent_message_delta",
        at: nowIso(),
        messageId,
        delta: first ? chunk : ` ${chunk}`,
      });
      first = false;
      await sleep(62);
    }

    if (!this.isLive(runId)) return;
    this.emit(runId, {
      id: messageId,
      type: "agent_message",
      at: nowIso(),
      content: text,
      streaming: false,
    });
  }

  private restoreRun(run: AgentRun): AgentRun {
    const folded = materializeRun(run);
    if (!isActiveStatus(folded.status)) return folded;
    return applyRunEvent(
      folded,
      statusEvent("stopped", "Simulation restored after reload"),
    );
  }

  private loadRuns(): AgentRun[] {
    try {
      const stored = window.localStorage.getItem(DEMO_STORAGE_KEY);
      if (stored) {
        const parsed: unknown = JSON.parse(stored);
        if (Array.isArray(parsed)) {
          const runs = parsed
            .filter(
              (item): item is AgentRun =>
                isRecord(item) &&
                typeof item.id === "string" &&
                Array.isArray(item.events) &&
                isRecord(item.email),
            )
            .map((item) => this.restoreRun(item));
          if (runs.length > 0) return runs;
        }
      }
    } catch {
      // Corrupted demo state: fall back to the seeds below.
    }

    const seeds = seedRuns();
    try {
      window.localStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify(seeds));
    } catch {
      // Storage may be unavailable; the in-memory demo still works.
    }
    return seeds;
  }

  private persist(): void {
    try {
      window.localStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify(this.runs));
    } catch {
      // Ignore quota/privacy-mode failures.
    }
  }
}

export function createMockApi(): MailroomApi {
  return new DemoApi();
}

export function resetDemoData(): void {
  try {
    window.localStorage.removeItem(DEMO_STORAGE_KEY);
  } catch {
    // Ignore.
  }
}
