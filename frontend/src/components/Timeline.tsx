import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { AgentRun, RunEvent } from "../types";
import { currentActivity } from "../lib/runView";
import { isActiveStatus } from "../lib/status";
import type { EmailSample } from "../lib/samples";
import { EmailCard } from "./EmailCard";
import { EmptyState } from "./EmptyState";
import { AgentMessage, RedirectMessage, WorkingRow } from "./Messages";
import { StatusRow } from "./StatusRow";
import { ToolCallView } from "./ToolCallView";
import { AlertIcon, ChevronDownIcon } from "./icons";

const EMPTY_EVENTS: RunEvent[] = [];

interface TimelineProps {
  run: AgentRun | null;
  initializing: boolean;
  onUseSample: (sample: EmailSample) => void;
}

export function Timeline({ run, initializing, onUseSample }: TimelineProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const pinnedRef = useRef(true);
  const [showJump, setShowJump] = useState(false);
  const events = run?.events ?? EMPTY_EVENTS;

  const content = useMemo(() => {
    const nodes: ReactNode[] = [];
    let previousStatus: string | null = null;

    for (const event of events) {
      if (event.type === "agent_message_delta") continue;

      if (event.type === "status") {
        if (event.status === "queued") continue;
        if (previousStatus === event.status) continue;
        previousStatus = event.status;
        nodes.push(<StatusRow key={event.id} event={event} />);
        continue;
      }

      previousStatus = null;

      switch (event.type) {
        case "agent_message":
          nodes.push(<AgentMessage key={event.id} event={event} />);
          break;
        case "redirect":
          nodes.push(<RedirectMessage key={event.id} event={event} />);
          break;
        case "tool_call":
          nodes.push(<ToolCallView key={event.callId} event={event} />);
          break;
        case "error":
          nodes.push(
            <div key={event.id} className="error-card" role="alert">
              <AlertIcon size={15} />
              <span>{event.message}</span>
            </div>,
          );
          break;
        default:
          break;
      }
    }

    return nodes;
  }, [events]);

  const lastEvent = events[events.length - 1];
  const isStreaming =
    lastEvent?.type === "agent_message" && lastEvent.streaming === true;
  const active = run ? isActiveStatus(run.status) : false;

  const signature = [
    run?.id ?? "empty",
    events.length,
    lastEvent?.id ?? "",
    lastEvent?.type === "agent_message" ? lastEvent.content.length : "",
    lastEvent?.type === "tool_call" ? lastEvent.state : "",
  ].join(":");

  // Active runs open at the live edge; finished/empty views open at the top.
  useEffect(() => {
    const stickToBottom = run ? isActiveStatus(run.status) : false;
    pinnedRef.current = stickToBottom;
    setShowJump(false);
    const element = scrollRef.current;
    if (element) {
      element.scrollTop = stickToBottom ? element.scrollHeight : 0;
    }
  }, [run?.id]);

  // Stick to the bottom while the agent works, unless the user scrolled up.
  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    if (pinnedRef.current) {
      element.scrollTop = element.scrollHeight;
    } else if (run && isActiveStatus(run.status)) {
      setShowJump(true);
    }
  }, [signature]);

  const handleScroll = () => {
    const element = scrollRef.current;
    if (!element) return;
    const distance =
      element.scrollHeight - element.scrollTop - element.clientHeight;
    const pinned = distance < 90;
    pinnedRef.current = pinned;
    if (pinned) setShowJump(false);
  };

  const jumpToLatest = () => {
    const element = scrollRef.current;
    pinnedRef.current = true;
    setShowJump(false);
    if (element) {
      element.scrollTo({ top: element.scrollHeight, behavior: "smooth" });
    }
  };

  return (
    <div className="timeline-shell">
      <div
        className="timeline"
        ref={scrollRef}
        onScroll={handleScroll}
        role="log"
        aria-label="Agent activity"
      >
        <div className="timeline-inner">
          {run ? (
            <>
              <EmailCard email={run.email} />
              {content}
              {active && !isStreaming ? (
                <WorkingRow activity={currentActivity(run)} />
              ) : null}
            </>
          ) : (
            <EmptyState
              initializing={initializing}
              onUseSample={onUseSample}
            />
          )}
        </div>
      </div>

      {showJump ? (
        <button type="button" className="jump-btn" onClick={jumpToLatest}>
          New activity
          <ChevronDownIcon size={13} />
        </button>
      ) : null}
    </div>
  );
}
