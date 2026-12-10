import {
  useEffect,
  useRef,
  type KeyboardEvent,
} from "react";
import { IS_DEMO } from "../config";
import { shortRunId } from "../lib/errors";
import { useAutoGrow } from "../hooks/useAutoGrow";
import { currentActivity } from "../lib/runView";
import type { AgentInfo, AgentRun } from "../types";
import { StatusDot } from "./Status";
import {
  BotIcon,
  CornerDownRightIcon,
  MailIcon,
  SendIcon,
} from "./icons";

export type ComposerMode = "email" | "redirect";

export interface EmailDraft {
  from: string;
  to: string;
  subject: string;
  body: string;
}

export interface ComposerFocus {
  token: number;
  field: "subject" | "body" | "redirect";
}

interface ComposerProps {
  mode: ComposerMode;
  onModeChange: (mode: ComposerMode) => void;
  draft: EmailDraft;
  onDraftChange: (patch: Partial<EmailDraft>) => void;
  redirectDraft: string;
  onRedirectDraftChange: (value: string) => void;
  run: AgentRun | null;
  canRedirect: boolean;
  agents: AgentInfo[];
  selectedAgent: string;
  onSelectAgent: (name: string) => void;
  sending: boolean;
  redirecting: boolean;
  onSubmitEmail: () => void;
  onSubmitRedirect: () => void;
  focus: ComposerFocus;
}

export function Composer({
  mode,
  onModeChange,
  draft,
  onDraftChange,
  redirectDraft,
  onRedirectDraftChange,
  run,
  canRedirect,
  agents,
  selectedAgent,
  onSelectAgent,
  sending,
  redirecting,
  onSubmitEmail,
  onSubmitRedirect,
  focus,
}: ComposerProps) {
  const subjectRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const redirectRef = useRef<HTMLTextAreaElement>(null);

  useAutoGrow(draft.body, bodyRef, 220);
  useAutoGrow(redirectDraft, redirectRef, 180);

  useEffect(() => {
    if (focus.token === 0) return;
    const target =
      focus.field === "subject"
        ? subjectRef.current
        : focus.field === "body"
          ? bodyRef.current
          : redirectRef.current;
    if (!target) return;
    target.focus();
    if (target instanceof HTMLTextAreaElement) {
      const end = target.value.length;
      target.setSelectionRange(end, end);
    } else {
      target.select();
    }
  }, [focus]);

  const emailValid = draft.body.trim().length > 0;
  const redirectValid = canRedirect && redirectDraft.trim().length > 0;
  const canSubmit =
    mode === "email"
      ? emailValid && !sending
      : redirectValid && !redirecting;
  const selectedAgentInfo = agents.find(
    (agent) => agent.name === selectedAgent,
  );

  const submit = () => {
    if (!canSubmit) return;
    if (mode === "email") onSubmitEmail();
    else onSubmitRedirect();
  };

  const handleShortcut = (event: KeyboardEvent<HTMLFormElement>) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      submit();
    }
  };

  return (
    <div className="composer-wrap">
      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
        onKeyDown={handleShortcut}
        noValidate
      >
        <div className="composer-head">
          <div className="segmented" role="tablist" aria-label="Composer mode">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "email"}
              className={mode === "email" ? "is-active" : ""}
              onClick={() => onModeChange("email")}
            >
              <MailIcon size={14} />
              New email
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "redirect"}
              className={mode === "redirect" ? "is-active" : ""}
              disabled={!canRedirect}
              title={
                canRedirect
                  ? "Send a live instruction to the running agent"
                  : "Redirect is available while a run is active"
              }
              onClick={() => {
                if (canRedirect) onModeChange("redirect");
              }}
            >
              <CornerDownRightIcon size={14} />
              Redirect
            </button>
          </div>

          <span className="composer-context">
            {mode === "email"
              ? IS_DEMO
                ? "Simulated inbox"
                : "Agent inbox"
              : run
                ? `Live steer · run ${shortRunId(run.id)}`
                : "No active run"}
          </span>
        </div>

        {mode === "email" ? (
          <div className="composer-body">
            <div className="agent-row">
              <span className="agent-row-label">Agent</span>
              <div
                className="agent-picker"
                role="radiogroup"
                aria-label="Agent for this email"
              >
                {agents.map((agent) => (
                  <button
                    key={agent.name}
                    type="button"
                    role="radio"
                    aria-checked={selectedAgent === agent.name}
                    className={`agent-option ${
                      selectedAgent === agent.name ? "is-active" : ""
                    }`}
                    onClick={() => onSelectAgent(agent.name)}
                    title={agent.description ?? agent.name}
                    disabled={sending}
                  >
                    <BotIcon size={12} />
                    {agent.name}
                  </button>
                ))}
              </div>
              <span
                className="agent-row-hint"
                title={selectedAgentInfo?.description ?? ""}
              >
                {selectedAgentInfo?.description ??
                  "The selected agent handles this email."}
              </span>
            </div>

            <div className="composer-fields">
              <label className="mini-field">
                <span>From</span>
                <input
                  type="text"
                  value={draft.from}
                  onChange={(event) =>
                    onDraftChange({ from: event.target.value })
                  }
                  placeholder="you@company.com"
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
              <label className="mini-field">
                <span>To</span>
                <input
                  type="text"
                  value={draft.to}
                  onChange={(event) =>
                    onDraftChange({ to: event.target.value })
                  }
                  placeholder="agent@5uai.example"
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
            </div>

            <input
              ref={subjectRef}
              className="subject-field"
              value={draft.subject}
              onChange={(event) =>
                onDraftChange({ subject: event.target.value })
              }
              placeholder="Subject"
              aria-label="Email subject"
              maxLength={180}
            />

            <textarea
              ref={bodyRef}
              className="body-field"
              value={draft.body}
              onChange={(event) =>
                onDraftChange({ body: event.target.value })
              }
              placeholder="Write your email… The agent reads it and takes it from there."
              aria-label="Email body"
              rows={2}
            />
          </div>
        ) : (
          <div className="composer-body">
            {run ? (
              <div className="redirect-banner">
                <StatusDot status={run.status} />
                <div className="redirect-banner-copy">
                  <span className="redirect-banner-title">
                    {run.email.subject || "(no subject)"}
                  </span>
                  <span className="redirect-banner-meta">
                    {currentActivity(run)}
                  </span>
                </div>
                <span
                  className="redirect-banner-flag"
                  title="Agent handling this run"
                >
                  {run.agent}
                </span>
              </div>
            ) : null}

            <textarea
              ref={redirectRef}
              className="body-field redirect-field"
              value={redirectDraft}
              onChange={(event) =>
                onRedirectDraftChange(event.target.value)
              }
              placeholder="Tell the agent what to do differently… e.g. “Skip the invoice and ask my manager first.”"
              aria-label="Redirect message"
              rows={2}
            />
          </div>
        )}

        <div className="composer-foot">
          <span className="composer-tip">
            {mode === "email"
              ? "The agent picks this up from the inbox and works through it step by step."
              : "Your redirect is delivered to the agent immediately and it adapts on its next step."}
          </span>

          <div className="composer-actions">
            <span
              className="shortcut-hint"
              title="Press Command (or Ctrl) + Enter to send"
            >
              <kbd>⌘</kbd>
              <kbd>↵</kbd>
            </span>
            <button
              type="submit"
              className="send-btn"
              disabled={!canSubmit}
            >
              {mode === "email" ? (
                sending ? (
                  <>
                    <span className="spinner" aria-hidden="true" />
                    Sending…
                  </>
                ) : (
                  <>
                    <SendIcon size={15} />
                    Send email
                  </>
                )
              ) : redirecting ? (
                <>
                  <span className="spinner" aria-hidden="true" />
                  Redirecting…
                </>
              ) : (
                <>
                  <CornerDownRightIcon size={15} />
                  Redirect agent
                </>
              )}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}
