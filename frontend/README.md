# 5uai Mailroom Console

A chat-style control room for the email-processing agent. Write an email, send
it into the simulated inbox, watch the agent work step by step, steer it with a
redirect, or stop it at any time.

Built with React 19 + TypeScript + Vite. No UI framework, no backend code — it
talks to the FastAPI service through a small, documented contract.

![Console layout](docs/screenshot.png)

> The screenshot is generated from the built-in demo. You can run the same
> interface against the real backend with one toggle.

## Features

- **Email composer** — From / To / Subject / Body, `⌘`/`Ctrl` + `Enter` to send.
- **Live run timeline** — email, agent messages (with token streaming support),
  expandable tool calls with arguments and results, status markers and errors.
- **Agent status** — running / waiting / stopped / completed / error, plus the
  current activity and active run, polled from `/api/agent/status`.
- **Stop** — from the chat header or the agent card; updates the status chip and
  timeline immediately.
- **Redirect** — a dedicated "Redirect" mode in the composer that sends a live
  instruction to the running agent. Only enabled while a run is active.
- **Multiple conversations** — every email becomes a run in the sidebar; active
  background runs keep streaming and updating their status.
- **SSE streaming** — per-run `EventSource` subscription with an automatic
  polling fallback and server status polling.
- **Demo mode** — a full browser-side simulation (with seeded runs, streaming,
  redirects and stop) so the UI works before the backend is ready.
- **Responsive** — sidebar becomes a drawer on small screens.

## Quick start

Requires Node.js 20.19+ (or 22.12+).

```bash
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173>. The app starts in **Demo** mode with two
historical runs, so you can send an email and watch the simulation right away.
The demo persists runs in `localStorage`; use **Reset demo** in the sidebar to
clear them.

### Talking to the FastAPI backend

1. Start the backend on `http://localhost:8000` (see
   [API_CONTRACT.md](API_CONTRACT.md)).
2. Enable CORS for `http://localhost:5173` (snippet in the contract).
3. Flip the **Demo / Live** switch in the top bar — the app reloads into live
   mode.

Or make live the default:

```bash
cp .env.example .env
# .env
VITE_API_BASE_URL=http://localhost:8000
VITE_USE_MOCK=false
npm run dev
```

The runtime mode is stored in `localStorage` (`mailroom.mode`) and can also be
forced with `?mode=live` or `?mode=demo` in the URL. The API client is created
once at boot, so changing modes reloads the page.

## Backend contract

The full request/response and SSE specification lives in
[**API_CONTRACT.md**](API_CONTRACT.md). The short version:

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/agent/emails` | Send an email, create a run |
| `GET` | `/api/agent/runs` | List runs for the sidebar |
| `GET` | `/api/agent/runs/{id}` | Full run + timeline |
| `GET` | `/api/agent/runs/{id}/events` | SSE event stream |
| `GET` | `/api/agent/status` | Agent status snapshot |
| `POST` | `/api/agent/runs/{id}/stop` | Stop a run |
| `POST` | `/api/agent/runs/{id}/redirect` | Send a redirect |

All endpoint paths are centralized in
[`src/api/endpoints.ts`](src/api/endpoints.ts). Responses are normalized
tolerantly (snake_case/camelCase, optional `{ "run": ... }` wrappers), so small
naming differences are easy to absorb. If the backend team chooses entirely
different routes, update that one file.

## Scripts

```bash
npm run dev        # Vite dev server
npm run typecheck  # tsc --noEmit
npm run build      # typecheck + production build
npm run preview    # preview the production build
```

## Project structure

```text
frontend/
├── API_CONTRACT.md          # contract for the FastAPI team
├── src/
│   ├── api/
│   │   ├── client.ts        # fetch + EventSource client for the live backend
│   │   ├── endpoints.ts     # all HTTP paths in one place
│   │   ├── mock.ts          # in-browser agent simulation
│   │   ├── demoData.ts      # seeded runs + demo scenarios
│   │   └── normalize.ts     # tolerant response/event parsing
│   ├── components/          # header, sidebar, timeline, composer, ...
│   ├── hooks/
│   │   ├── useMailroom.ts   # run list, streams, status, stop/redirect actions
│   │   └── useAutoGrow.ts
│   ├── lib/                 # run store reducer, status helpers, formatting
│   ├── App.tsx
│   ├── styles.css
│   └── types.ts             # Email / Run / Event / API types
└── ...
```

## Notes and assumptions

- The agent is modeled as processing a queue of email runs. Several runs can be
  active from the UI's perspective; one SSE connection is kept per active run.
- A redirect is a message to the current run, not a new email. The backend can
  treat it as a steering instruction to the agent loop.
- Redirect and stop responses are expected to include the updated run (or a
  `{ "run": ... }` wrapper). If they do not, the UI still preserves local events
  and the SSE stream can deliver the update.
- "Stop" is terminal in this UI. There is intentionally no resume button; send a
  new email to start a new run.
- The demo backend is a simulation only; it is not imported in live mode.
