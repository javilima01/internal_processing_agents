import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { FALLBACK_AGENTS } from "../api/agents";
import { AGENT_STORAGE_KEY, IS_DEMO } from "../config";
import { toMessage } from "../lib/errors";
import {
  applyEventToRunList,
  mergeRunLists,
  sortRuns,
} from "../lib/runStore";
import { currentActivity } from "../lib/runView";
import { isActiveStatus } from "../lib/status";
import type {
  AgentInfo,
  AgentRun,
  AgentStatus,
  SendEmailInput,
} from "../types";

export type ConnectionState = "demo" | "connecting" | "live" | "offline";

export interface Notice {
  kind: "error" | "info";
  text: string;
}

export interface MailroomController {
  runs: AgentRun[];
  selectedRun: AgentRun | null;
  selectedRunId: string | null;
  activeRun: AgentRun | null;
  agents: AgentInfo[];
  selectedAgent: string;
  agentStatus: AgentStatus | "idle";
  agentActivity: string;
  connection: ConnectionState;
  initializing: boolean;
  notice: Notice | null;
  sending: boolean;
  stopping: boolean;
  redirecting: boolean;
  selectRun: (runId: string) => void;
  setSelectedAgent: (name: string) => void;
  sendEmail: (input: SendEmailInput) => Promise<boolean>;
  redirect: (runId: string, message: string) => Promise<boolean>;
  stop: (runId: string) => Promise<void>;
  dismissNotice: () => void;
}

function loadSavedAgent(): string {
  try {
    return window.localStorage.getItem(AGENT_STORAGE_KEY) || "default";
  } catch {
    return "default";
  }
}

function persistAgent(name: string): void {
  try {
    window.localStorage.setItem(AGENT_STORAGE_KEY, name);
  } catch {
    // Best-effort preference only.
  }
}

export function useMailroom(): MailroomController {
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [agents, setAgents] = useState<AgentInfo[]>(FALLBACK_AGENTS);
  const [selectedAgent, setSelectedAgentState] = useState(loadSavedAgent);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [connection, setConnection] = useState<ConnectionState>(
    IS_DEMO ? "demo" : "connecting",
  );
  const [initializing, setInitializing] = useState(true);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [redirecting, setRedirecting] = useState(false);

  // Load the agent catalog from the backend (or the demo catalog).
  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const list = await api.listAgents();
        if (!alive) return;
        if (list.length > 0) setAgents(list);
        if (!IS_DEMO) setConnection("live");
      } catch {
        if (!alive) return;
        setAgents(FALLBACK_AGENTS);
        if (!IS_DEMO) setConnection("offline");
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // Load runs cached by this browser. The backend has no run-list endpoint.
  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const list = await api.listRuns();
        if (!alive) return;
        const sorted = sortRuns(list);
        setRuns((previous) => mergeRunLists(previous, sorted));
        setSelectedRunId((current) => current ?? sorted[0]?.id ?? null);
      } catch (error) {
        if (!alive) return;
        setNotice({
          kind: "error",
          text: `Couldn't load the run list. ${toMessage(error)}`,
        });
      } finally {
        if (alive) setInitializing(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // Keep a valid selection when runs arrive asynchronously.
  useEffect(() => {
    if (selectedRunId || runs.length === 0) return;
    setSelectedRunId(sortRuns(runs)[0]?.id ?? null);
  }, [runs, selectedRunId]);

  // Keep the selected agent valid when the catalog changes.
  useEffect(() => {
    if (agents.length === 0) return;
    if (agents.some((agent) => agent.name === selectedAgent)) return;
    const next =
      agents.find((agent) => agent.name === "default")?.name ??
      agents[0].name;
    setSelectedAgentState(next);
    persistAgent(next);
  }, [agents, selectedAgent]);

  // Refresh the selected run when it is opened (e.g. after a reload).
  useEffect(() => {
    if (!selectedRunId) return;
    let alive = true;
    void api
      .getRun(selectedRunId)
      .then((run) => {
        if (alive) setRuns((previous) => mergeRunLists(previous, [run]));
      })
      .catch(() => {
        // The poll loop provides another chance.
      });
    return () => {
      alive = false;
    };
  }, [selectedRunId]);

  const activeIds = useMemo(
    () =>
      runs
        .filter((run) => isActiveStatus(run.status))
        .map((run) => run.id)
        .sort()
        .join(","),
    [runs],
  );

  // Poll every active run, including background ones, so the sidebar updates.
  useEffect(() => {
    if (!activeIds) return;
    const ids = activeIds.split(",");
    const markConnected = () =>
      setConnection(IS_DEMO ? "demo" : "live");

    const unsubscribers = ids.map((runId) =>
      api.subscribe(runId, {
        onEvent: (event) => {
          setRuns((previous) => applyEventToRunList(previous, runId, event));
          markConnected();
        },
        onSnapshot: (run) => {
          setRuns((previous) => mergeRunLists(previous, [run]));
          markConnected();
        },
        onOpen: markConnected,
        onError: () => {
          if (!IS_DEMO) setConnection("offline");
        },
      }),
    );

    return () => {
      for (const unsubscribe of unsubscribers) unsubscribe();
    };
  }, [activeIds]);

  // While the backend is unreachable, retry the agent catalog periodically.
  useEffect(() => {
    if (IS_DEMO) return;
    let disposed = false;
    let inFlight = false;

    const check = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const list = await api.listAgents();
        if (disposed) return;
        if (list.length > 0) setAgents(list);
        setConnection("live");
      } catch {
        if (!disposed) setConnection("offline");
      } finally {
        inFlight = false;
      }
    };

    const interval = window.setInterval(() => void check(), 15_000);
    return () => {
      disposed = true;
      window.clearInterval(interval);
    };
  }, []);

  const selectedRun = useMemo(
    () => runs.find((run) => run.id === selectedRunId) ?? null,
    [runs, selectedRunId],
  );

  const activeRun = useMemo(() => {
    const active = runs.filter((run) => isActiveStatus(run.status));
    return (
      active.find((run) => run.status === "running") ??
      active.find((run) => run.status === "waiting") ??
      active.find((run) => run.status === "queued") ??
      null
    );
  }, [runs]);

  const agentStatus: AgentStatus | "idle" = activeRun?.status ?? "idle";
  const agentActivity = activeRun
    ? currentActivity(activeRun)
    : "Ready for the next email.";

  const selectRun = useCallback((runId: string) => {
    setSelectedRunId(runId);
    setNotice(null);
  }, []);

  const setSelectedAgent = useCallback((name: string) => {
    setSelectedAgentState(name);
    persistAgent(name);
  }, []);

  const sendEmail = useCallback(
    async (input: SendEmailInput): Promise<boolean> => {
      setSending(true);
      setNotice(null);
      try {
        const { run } = await api.sendEmail(input);
        setRuns((previous) => mergeRunLists(previous, [run]));
        setSelectedRunId(run.id);
        if (!IS_DEMO) setConnection("live");
        return true;
      } catch (error) {
        setNotice({
          kind: "error",
          text: `Couldn't send the email. ${toMessage(error)}`,
        });
        return false;
      } finally {
        setSending(false);
      }
    },
    [],
  );

  const redirect = useCallback(
    async (runId: string, message: string): Promise<boolean> => {
      setRedirecting(true);
      setNotice(null);
      try {
        const run = await api.redirectRun(runId, message);
        setRuns((previous) => mergeRunLists(previous, [run]));
        if (!IS_DEMO) setConnection("live");
        return true;
      } catch (error) {
        setNotice({
          kind: "error",
          text: `Couldn't redirect the agent. ${toMessage(error)}`,
        });
        return false;
      } finally {
        setRedirecting(false);
      }
    },
    [],
  );

  const stop = useCallback(async (runId: string): Promise<void> => {
    setStopping(true);
    setNotice(null);
    try {
      const run = await api.stopRun(runId);
      setRuns((previous) => mergeRunLists(previous, [run]));
      if (!IS_DEMO) setConnection("live");
    } catch (error) {
      setNotice({
        kind: "error",
        text: `Couldn't stop the agent. ${toMessage(error)}`,
      });
    } finally {
      setStopping(false);
    }
  }, []);

  const dismissNotice = useCallback(() => setNotice(null), []);

  return {
    runs,
    selectedRun,
    selectedRunId,
    activeRun,
    agents,
    selectedAgent,
    agentStatus,
    agentActivity,
    connection,
    initializing,
    notice,
    sending,
    stopping,
    redirecting,
    selectRun,
    setSelectedAgent,
    sendEmail,
    redirect,
    stop,
    dismissNotice,
  };
}
