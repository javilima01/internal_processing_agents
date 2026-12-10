import { API_LABEL } from "../api/endpoints";
import type { Mode } from "../config";
import type { AgentRun, AgentStatus } from "../types";
import { STATUS_LABELS } from "../lib/status";
import { relativeTime } from "../lib/time";
import { summarizeRun } from "../lib/runView";
import { AgentAvatar } from "./AgentAvatar";
import { StatusDot } from "./Status";
import {
  ActivityIcon,
  CloseIcon,
  PlusIcon,
  RefreshIcon,
  StopIcon,
} from "./icons";

interface SidebarProps {
  runs: AgentRun[];
  selectedRunId: string | null;
  agentStatus: AgentStatus | "idle";
  agentActivity: string;
  activeRun: AgentRun | null;
  stopping: boolean;
  mode: Mode;
  open: boolean;
  onClose: () => void;
  onSelect: (runId: string) => void;
  onCompose: () => void;
  onStop: (runId: string) => void;
  onReset: () => void;
}

function RunItem({
  run,
  active,
  onSelect,
}: {
  run: AgentRun;
  active: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      className={`run-item ${active ? "is-active" : ""}`}
      onClick={onSelect}
      aria-current={active ? "true" : undefined}
    >
      <StatusDot status={run.status} className="run-item-dot" />
      <span className="run-item-body">
        <span className="run-item-top">
          <span className="run-item-subject">
            {run.email.subject || "(no subject)"}
          </span>
          <span className="run-item-time">
            {relativeTime(run.createdAt)}
          </span>
        </span>
        <span className="run-item-snippet">
          <span className="run-item-agent">{run.agent}</span>
          {" · "}
          {summarizeRun(run)}
        </span>
      </span>
    </button>
  );
}

export function Sidebar({
  runs,
  selectedRunId,
  agentStatus,
  agentActivity,
  activeRun,
  stopping,
  mode,
  open,
  onClose,
  onSelect,
  onCompose,
  onStop,
  onReset,
}: SidebarProps) {
  const isWorking = agentStatus === "running" || agentStatus === "queued" || agentStatus === "waiting";

  return (
    <aside
      className={`sidebar ${open ? "is-open" : ""}`}
      aria-label="Conversations and agent controls"
    >
      <div className="sidebar-head">
        <div className="sidebar-title-row">
          <h2>Conversations</h2>
          <span className="count-pill">{runs.length}</span>
          <button
            type="button"
            className="icon-btn sidebar-close"
            onClick={onClose}
            aria-label="Close conversations"
          >
            <CloseIcon size={16} />
          </button>
        </div>
        <button type="button" className="compose-btn" onClick={onCompose}>
          <PlusIcon size={15} />
          New email
        </button>
      </div>

      <nav className="run-list" aria-label="Email runs">
        {runs.length === 0 ? (
          <p className="run-list-empty">
            No emails yet. Send one below to wake the agent.
          </p>
        ) : (
          runs.map((run) => (
            <RunItem
              key={run.id}
              run={run}
              active={run.id === selectedRunId}
              onSelect={() => onSelect(run.id)}
            />
          ))
        )}
      </nav>

      <section className="agent-card" aria-label="Agent status">
        <div className="agent-card-head">
          <AgentAvatar size="sm" />
          <div className="agent-card-id">
            <span className="agent-card-title">Mailroom agent</span>
            <span className="agent-card-state">
              <StatusDot status={agentStatus} />
              {STATUS_LABELS[agentStatus]}
            </span>
          </div>
          <span
            className={`agent-pulse ${isWorking ? "is-working" : ""}`}
            title={isWorking ? "Agent is working" : "Agent is idle"}
          >
            <ActivityIcon size={15} />
          </span>
        </div>

        <p className="agent-card-activity">{agentActivity}</p>

        {activeRun ? (
          <p className="agent-card-run" title={activeRun.email.subject}>
            Working on <span>{activeRun.email.subject}</span>
          </p>
        ) : null}

        <button
          type="button"
          className="btn btn-danger btn-block"
          onClick={() => {
            if (activeRun) onStop(activeRun.id);
          }}
          disabled={!activeRun || stopping}
        >
          {stopping ? (
            <span className="spinner" aria-hidden="true" />
          ) : (
            <StopIcon size={12} />
          )}
          {stopping ? "Stopping…" : "Stop agent"}
        </button>

        <div className="agent-card-foot">
          <span className="agent-card-source">
            {mode === "demo" ? "Simulated locally" : API_LABEL}
          </span>
          {mode === "demo" ? (
            <button type="button" className="link-btn" onClick={onReset}>
              <RefreshIcon size={11} />
              Reset demo
            </button>
          ) : null}
        </div>
      </section>
    </aside>
  );
}
