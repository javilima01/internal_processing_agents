import { API_BASE_URL, API_LABEL } from "../api/endpoints";
import { switchMode, type Mode } from "../config";
import type { ConnectionState } from "../hooks/useMailroom";
import { MenuIcon, MailIcon, SparkIcon } from "./icons";

interface AppHeaderProps {
  mode: Mode;
  connection: ConnectionState;
  onOpenSidebar: () => void;
}

const CONNECTION_LABEL: Record<ConnectionState, string> = {
  demo: "Simulation",
  connecting: "Connecting…",
  live: "Live",
  offline: "Offline",
};

function connectionTitle(
  mode: Mode,
  connection: ConnectionState,
): string {
  if (mode === "demo") {
    return "Demo mode: the agent is simulated locally in your browser.";
  }
  const target = API_BASE_URL || "the backend via the Vite proxy";
  if (connection === "offline") {
    return `Cannot reach ${target}. Is FastAPI running${API_BASE_URL ? " and CORS enabled" : ""}?`;
  }
  return `Connected to ${target}.`;
}

export function AppHeader({
  mode,
  connection,
  onOpenSidebar,
}: AppHeaderProps) {
  return (
    <header className="topbar">
      <button
        type="button"
        className="icon-btn sidebar-toggle"
        onClick={onOpenSidebar}
        aria-label="Open conversations"
      >
        <MenuIcon size={18} />
      </button>

      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          <MailIcon size={17} />
        </span>
        <span className="brand-copy">
          <span className="brand-name">
            5uai <em>mailroom</em>
          </span>
          <span className="brand-sub">agent console</span>
        </span>
      </div>

      <div className="topbar-spacer" />

      <span
        className={`conn-chip is-${connection}`}
        title={connectionTitle(mode, connection)}
      >
        <span className="conn-dot" aria-hidden="true" />
        {CONNECTION_LABEL[connection]}
        {connection === "live" ? (
          <span className="conn-host">{API_LABEL}</span>
        ) : null}
      </span>

      <div
        className="mode-switch"
        role="group"
        aria-label="Data source"
        title="Switch between the local simulation and the FastAPI backend (reloads the app)."
      >
        <button
          type="button"
          className={mode === "demo" ? "is-active" : ""}
          aria-pressed={mode === "demo"}
          onClick={() => {
            if (mode !== "demo") switchMode("demo");
          }}
        >
          <SparkIcon size={12} />
          Demo
        </button>
        <button
          type="button"
          className={mode === "live" ? "is-active" : ""}
          aria-pressed={mode === "live"}
          onClick={() => {
            if (mode !== "live") switchMode("live");
          }}
        >
          <span className="live-dot" aria-hidden="true" />
          Live
        </button>
      </div>
    </header>
  );
}
