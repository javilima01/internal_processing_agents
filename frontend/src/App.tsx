import { useCallback, useEffect, useState } from "react";
import { API_BASE_URL } from "./api/endpoints";
import { resetDemoData } from "./api/mock";
import { AppHeader } from "./components/AppHeader";
import { ChatHeader } from "./components/ChatHeader";
import {
  Composer,
  type ComposerFocus,
  type ComposerMode,
  type EmailDraft,
} from "./components/Composer";
import { NoticeBar } from "./components/NoticeBar";
import { Sidebar } from "./components/Sidebar";
import { Timeline } from "./components/Timeline";
import {
  DEFAULT_FROM,
  DEFAULT_TO,
  FROM_STORAGE_KEY,
  MODE,
} from "./config";
import { useMailroom } from "./hooks/useMailroom";
import type { EmailSample } from "./lib/samples";
import { isActiveStatus } from "./lib/status";

function loadSavedFrom(): string {
  try {
    return window.localStorage.getItem(FROM_STORAGE_KEY) || DEFAULT_FROM;
  } catch {
    return DEFAULT_FROM;
  }
}

export default function App() {
  const mailroom = useMailroom();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [composerMode, setComposerMode] = useState<ComposerMode>("email");
  const [draft, setDraft] = useState<EmailDraft>(() => ({
    from: loadSavedFrom(),
    to: DEFAULT_TO,
    subject: "",
    body: "",
  }));
  const [redirectDraft, setRedirectDraft] = useState("");
  const [focus, setFocus] = useState<ComposerFocus>({
    token: 0,
    field: "body",
  });

  const selectedRun = mailroom.selectedRun;
  const canRedirect = selectedRun
    ? isActiveStatus(selectedRun.status)
    : false;

  useEffect(() => {
    if (!canRedirect && composerMode === "redirect") {
      setComposerMode("email");
    }
  }, [canRedirect, composerMode]);

  useEffect(() => {
    const subject = selectedRun?.email.subject;
    document.title = subject
      ? `${subject} · 5uai mailroom`
      : "5uai · Mailroom Console";
  }, [selectedRun?.email.subject]);

  const patchDraft = useCallback((patch: Partial<EmailDraft>) => {
    setDraft((current) => ({ ...current, ...patch }));
  }, []);

  const focusComposer = useCallback((field: ComposerFocus["field"]) => {
    setFocus((current) => ({ token: current.token + 1, field }));
  }, []);

  const openComposer = useCallback(() => {
    setComposerMode("email");
    setSidebarOpen(false);
    focusComposer("subject");
  }, [focusComposer]);

  const useSample = useCallback(
    (sample: EmailSample) => {
      setComposerMode("email");
      setDraft((current) => ({
        ...current,
        subject: sample.subject,
        body: sample.body,
      }));
      setSidebarOpen(false);
      focusComposer("body");
    },
    [focusComposer],
  );

  const handleModeChange = useCallback(
    (next: ComposerMode) => {
      setComposerMode(next);
      focusComposer(next === "email" ? "body" : "redirect");
    },
    [focusComposer],
  );

  const handleSubmitEmail = async () => {
    const body = draft.body.trim();
    if (!body || mailroom.sending) return;

    const from = draft.from.trim() || DEFAULT_FROM;
    const to = draft.to.trim() || DEFAULT_TO;
    const sent = await mailroom.sendEmail({
      from,
      to,
      subject: draft.subject.trim(),
      body,
      agent: mailroom.selectedAgent,
    });
    if (!sent) return;

    try {
      window.localStorage.setItem(FROM_STORAGE_KEY, from);
    } catch {
      // Draft persistence is best-effort.
    }

    setDraft((current) => ({
      ...current,
      from,
      subject: "",
      body: "",
    }));
    setSidebarOpen(false);
    focusComposer("subject");
  };

  const handleSubmitRedirect = async () => {
    if (!selectedRun || !canRedirect) return;
    const message = redirectDraft.trim();
    if (!message || mailroom.redirecting) return;

    const sent = await mailroom.redirect(selectedRun.id, message);
    if (sent) {
      setRedirectDraft("");
      focusComposer("redirect");
    }
  };

  const handleSelectRun = useCallback(
    (runId: string) => {
      mailroom.selectRun(runId);
      setSidebarOpen(false);
    },
    [mailroom],
  );

  const handleStop = useCallback(
    (runId: string) => {
      void mailroom.stop(runId);
    },
    [mailroom],
  );

  const handleReset = useCallback(() => {
    const confirmed = window.confirm(
      "Reset the demo inbox? This removes all locally stored runs.",
    );
    if (!confirmed) return;
    resetDemoData();
    window.location.reload();
  }, []);

  const backendTarget = API_BASE_URL || "the local backend via the Vite proxy";
  const connectionNotice =
    MODE === "live" &&
    mailroom.connection === "offline" &&
    !mailroom.notice
      ? {
          kind: "error" as const,
          text: `Live backend unreachable at ${backendTarget}. Retrying — check that FastAPI is running${API_BASE_URL ? " and that CORS allows this origin" : ""}.`,
        }
      : null;
  const activeNotice = mailroom.notice ?? connectionNotice;

  return (
    <div className="app">
      <AppHeader
        mode={MODE}
        connection={mailroom.connection}
        onOpenSidebar={() => setSidebarOpen(true)}
      />

      <div className="workspace">
        {sidebarOpen ? (
          <button
            type="button"
            className="scrim"
            aria-label="Close conversations"
            tabIndex={-1}
            onClick={() => setSidebarOpen(false)}
          />
        ) : null}

        <Sidebar
          runs={mailroom.runs}
          selectedRunId={mailroom.selectedRunId}
          agentStatus={mailroom.agentStatus}
          agentActivity={mailroom.agentActivity}
          activeRun={mailroom.activeRun}
          stopping={mailroom.stopping}
          mode={MODE}
          open={sidebarOpen}
          onClose={() => setSidebarOpen(false)}
          onSelect={handleSelectRun}
          onCompose={openComposer}
          onStop={handleStop}
          onReset={handleReset}
        />

        <main className="main-panel">
          <ChatHeader
            run={selectedRun}
            stopping={mailroom.stopping}
            onStop={handleStop}
          />

          {activeNotice ? (
            <div className="notice-wrap">
              <NoticeBar
                notice={activeNotice}
                onDismiss={
                  mailroom.notice ? mailroom.dismissNotice : undefined
                }
              />
            </div>
          ) : null}

          <Timeline
            run={selectedRun}
            initializing={mailroom.initializing}
            onUseSample={useSample}
          />

          <Composer
            mode={composerMode}
            onModeChange={handleModeChange}
            draft={draft}
            onDraftChange={patchDraft}
            redirectDraft={redirectDraft}
            onRedirectDraftChange={setRedirectDraft}
            run={selectedRun}
            canRedirect={canRedirect}
            agents={mailroom.agents}
            selectedAgent={mailroom.selectedAgent}
            onSelectAgent={mailroom.setSelectedAgent}
            sending={mailroom.sending}
            redirecting={mailroom.redirecting}
            onSubmitEmail={() => {
              void handleSubmitEmail();
            }}
            onSubmitRedirect={() => {
              void handleSubmitRedirect();
            }}
            focus={focus}
          />
        </main>
      </div>
    </div>
  );
}
