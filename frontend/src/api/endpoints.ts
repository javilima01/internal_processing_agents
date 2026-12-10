import { IS_DEMO } from "../config";

/**
 * The backend uses path-based routes without an /api prefix. During local
 * development these are proxied by Vite to http://localhost:8000 (see
 * vite.config.ts), which avoids needing CORS on the backend.
 *
 * For a deployed backend set VITE_API_BASE_URL to its origin and enable CORS.
 */
const configuredBase = (import.meta.env.VITE_API_BASE_URL ?? "").trim();

export const API_BASE_URL =
  configuredBase && configuredBase !== "/"
    ? configuredBase.replace(/\/+$/, "")
    : "";

export const API_PROXY_TARGET = "http://localhost:8000";

export const endpoints = {
  health: "/health",
  agents: "/agents",
  start: (agentName: string) =>
    `/agents/${encodeURIComponent(agentName)}/start`,
  status: (runId: string) =>
    `/agents/${encodeURIComponent(runId)}/status`,
  stop: (runId: string) => `/agents/${encodeURIComponent(runId)}/stop`,
  redirect: (runId: string) =>
    `/agents/${encodeURIComponent(runId)}/redirect`,
};

export const API_LABEL = IS_DEMO
  ? "Local simulation"
  : API_BASE_URL.replace(/^https?:\/\//, "") || "via Vite proxy";
