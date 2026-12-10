export type Mode = "demo" | "live";

const MODE_KEY = "mailroom.mode";

export function resolveMode(): Mode {
  if (typeof window === "undefined") return "demo";

  const fromQuery = new URLSearchParams(window.location.search).get("mode");
  if (fromQuery === "live" || fromQuery === "demo") return fromQuery;

  const stored = window.localStorage.getItem(MODE_KEY);
  if (stored === "live" || stored === "demo") return stored;

  return (import.meta.env.VITE_USE_MOCK ?? "true").toLowerCase() === "false"
    ? "live"
    : "demo";
}

/** Switch modes by reloading the app; the API client is created once at boot. */
export function switchMode(mode: Mode): void {
  window.localStorage.setItem(MODE_KEY, mode);
  const url = new URL(window.location.href);
  url.searchParams.delete("mode");
  window.location.replace(url.toString());
}

export const MODE: Mode = resolveMode();
export const IS_DEMO = MODE === "demo";
export const DEMO_STORAGE_KEY = "mailroom.demo.runs.v1";
export const LIVE_STORAGE_KEY = "mailroom.live.runs.v1";
export const FROM_STORAGE_KEY = "mailroom.from";
export const AGENT_STORAGE_KEY = "mailroom.agent";
export const DEFAULT_FROM = "you@5uai.example";
export const DEFAULT_TO = "agent@5uai.example";
