import type { AgentRun } from "../types";
import { shortRunId } from "../lib/errors";
import { currentActivity } from "../lib/runView";
import { isActiveStatus } from "../lib/status";
import { relativeTime } from "../lib/time";
import { StatusChip } from "./Status";
import { BotIcon, StopIcon } from "./icons";

interface ChatHeaderProps {
  run: AgentRun | null;
  stopping: boolean;
  onStop: (runId: string) => void;
}

export function ChatHeader({ run, stopping, onStop }: ChatHeaderProps) {
  const active = run ? isActiveStatus(run.status) : false;

  return (
    <header className="chat-header">
      <div className="chat-heading">
        <div className="chat-title-row">
          <h1>{run ? run.email.subject || "(no subject)" : "New conversation"}</h1>
          {run ? <StatusChip status={run.status} /> : null}
        </div>
        <div className="chat-meta">
          {run ? (
            <>
              <span className="chat-from" title={run.email.from}>
                {run.email.from}
              </span>
              <span className="dot-sep" aria-hidden="true">
                ·
              </span>
              <span>{relativeTime(run.email.createdAt)}</span>
              <span className="dot-sep" aria-hidden="true">
                ·
              </span>
              <span
                className="agent-tag"
                title={`Handled by the ${run.agent} agent`}
              >
                <BotIcon size={10} />
                {run.agent}
              </span>
              <span className="dot-sep" aria-hidden="true">
                ·
              </span>
              <span className="run-id" title={`Run ID: ${run.id}`}>
                run {shortRunId(run.id)}
              </span>
              {active ? (
                <>
                  <span className="dot-sep" aria-hidden="true">
                    ·
                  </span>
                  <span className="chat-activity">{currentActivity(run)}</span>
                </>
              ) : null}
            </>
          ) : (
            <span>Send an email to start a run</span>
          )}
        </div>
      </div>

      <div className="chat-actions">
        {run && active ? (
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => onStop(run.id)}
            disabled={stopping}
          >
            {stopping ? (
              <span className="spinner" aria-hidden="true" />
            ) : (
              <StopIcon size={12} />
            )}
            <span>{stopping ? "Stopping…" : "Stop agent"}</span>
          </button>
        ) : null}
      </div>
    </header>
  );
}
