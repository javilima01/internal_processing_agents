import type { AgentMessageEvent, RedirectEvent } from "../types";
import { clock } from "../lib/time";
import { AgentAvatar } from "./AgentAvatar";
import { CornerDownRightIcon } from "./icons";

export function TypingDots() {
  return (
    <span className="typing-dots" aria-label="Agent is typing">
      <i />
      <i />
      <i />
    </span>
  );
}

export function AgentMessage({ event }: { event: AgentMessageEvent }) {
  return (
    <div className="msg-row msg-agent">
      <AgentAvatar size="sm" />
      <div className="msg-stack">
        <div className="msg-meta">
          <span className="msg-author">Inbox agent</span>
          <span className="msg-time">{clock(event.at)}</span>
        </div>
        <div className="msg-bubble agent-bubble" aria-live="polite">
          {event.content ? (
            <span className="msg-text">{event.content}</span>
          ) : (
            <TypingDots />
          )}
          {event.streaming && event.content ? (
            <span className="stream-caret" aria-hidden="true" />
          ) : null}
        </div>
      </div>
    </div>
  );
}

export function RedirectMessage({ event }: { event: RedirectEvent }) {
  return (
    <div className="msg-row msg-user">
      <div className="msg-stack is-user">
        <div className="msg-meta is-user">
          <span className="msg-time">{clock(event.at)}</span>
          <span className="msg-author">You redirected the agent</span>
        </div>
        <div className="msg-bubble user-bubble">
          <CornerDownRightIcon size={14} className="user-bubble-icon" />
          <span className="msg-text">{event.content}</span>
        </div>
      </div>
    </div>
  );
}

export function WorkingRow({ activity }: { activity: string }) {
  return (
    <div className="working-row" aria-live="polite">
      <span className="working-line" aria-hidden="true" />
      <TypingDots />
      <span className="working-activity">{activity}</span>
      <span className="working-line" aria-hidden="true" />
    </div>
  );
}
