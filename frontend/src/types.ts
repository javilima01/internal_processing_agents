export type AgentStatus =
  | "queued"
  | "running"
  | "waiting"
  | "stopped"
  | "completed"
  | "error";

export interface AgentInfo {
  name: string;
  description: string | null;
  source?: string;
}

export interface EmailMessage {
  id: string;
  from: string;
  to: string;
  subject: string;
  body: string;
  createdAt: string;
}

interface EventBase {
  id: string;
  at: string;
}

export interface StatusEvent extends EventBase {
  type: "status";
  status: AgentStatus;
  detail?: string;
}

export interface AgentMessageEvent extends EventBase {
  type: "agent_message";
  content: string;
  streaming?: boolean;
}

/** Incremental tokens. Used by the local demo backend; live backends may send full messages instead. */
export interface AgentMessageDeltaEvent extends EventBase {
  type: "agent_message_delta";
  messageId: string;
  delta: string;
}

export interface ToolCallEvent extends EventBase {
  type: "tool_call";
  callId: string;
  name: string;
  arguments: Record<string, unknown>;
  state: "running" | "ok" | "error";
  result?: string;
}

export interface RedirectEvent extends EventBase {
  type: "redirect";
  content: string;
}

export interface RunErrorEvent extends EventBase {
  type: "error";
  message: string;
}

export type RunEvent =
  | StatusEvent
  | AgentMessageEvent
  | AgentMessageDeltaEvent
  | ToolCallEvent
  | RedirectEvent
  | RunErrorEvent;

export interface AgentRun {
  id: string;
  /** Name of the agent from GET /agents that handled this run. */
  agent: string;
  email: EmailMessage;
  status: AgentStatus;
  createdAt: string;
  updatedAt: string;
  events: RunEvent[];
}

export interface SendEmailInput {
  from: string;
  to: string;
  subject: string;
  body: string;
  /** Agent selected in the composer (default, orchestrator, router, ...). */
  agent: string;
}

export interface SendEmailResult {
  email: EmailMessage;
  run: AgentRun;
}

export interface StreamHandlers {
  onEvent: (event: RunEvent) => void;
  onSnapshot?: (run: AgentRun) => void;
  onOpen?: () => void;
  onError?: () => void;
}

/** The backend/demo contract used by the console. */
export interface MailroomApi {
  listAgents(): Promise<AgentInfo[]>;
  listRuns(): Promise<AgentRun[]>;
  getRun(runId: string): Promise<AgentRun>;
  sendEmail(input: SendEmailInput): Promise<SendEmailResult>;
  stopRun(runId: string): Promise<AgentRun>;
  redirectRun(runId: string, message: string): Promise<AgentRun>;
  subscribe(runId: string, handlers: StreamHandlers): () => void;
}
