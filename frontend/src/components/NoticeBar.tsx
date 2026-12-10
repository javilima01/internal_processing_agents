import type { Notice } from "../hooks/useMailroom";
import { AlertIcon, CloseIcon } from "./icons";

interface NoticeBarProps {
  notice: Notice;
  onDismiss?: () => void;
}

export function NoticeBar({ notice, onDismiss }: NoticeBarProps) {
  return (
    <div
      className={`notice is-${notice.kind}`}
      role={notice.kind === "error" ? "alert" : "status"}
    >
      <AlertIcon size={15} className="notice-icon" />
      <span className="notice-text">{notice.text}</span>
      {onDismiss ? (
        <button
          type="button"
          className="icon-btn notice-close"
          onClick={onDismiss}
          aria-label="Dismiss notice"
        >
          <CloseIcon size={14} />
        </button>
      ) : null}
    </div>
  );
}
