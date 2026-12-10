# 5uai Mailroom Console

A chat-style control room for the email-processing agents. Write an email,
choose which agent should handle it, watch the run, steer it with a redirect, or
stop it at any time.

Built with React 19 + TypeScript + Vite. The backend is the FastAPI control
plane in [`src/backend`](../src/backend).

![Console layout](docs/screenshot.png)

## Features

- **Agent picker** — populated from `GET /agents`, so every top-level agent
  discovered in `src/agents` appears automatically (`default`, `orchestrator`,
  `router`, `topic`, ...). The last selection is remembered.
- **Email composer** — From / To / Subject / Body, `⌘`/`Ctrl` + `Enter` to
  send. The email becomes the agent's task message.
- **Live run timeline** — email, agent messages, expandable tool calls with
  arguments/results, redirects, status markers and errors.
- **Agent status** — running / queued / stopped / completed / error, with the
  current activity and active run.
- **Stop** — from the chat header or the agent card.
- **Redirect** — a dedicated "Redirect" mode in the composer that sends a live
  instruction to the running agent.
- **Multiple conversations** — every email becomes a run in the sidebar with
  its agent shown next to it.
- **Polling integration** — the console polls each active run (the backend has
  no event stream), caches runs locally, and recovers gracefully if the backend
  restarts.
- **Demo mode** — a full browser-side simulation with seeded runs, streaming,
  redirects and stop, so the UI works without the backend.
- **Responsive** — the sidebar becomes a drawer on small screens.

## Quick start

Requires Node.js 20.19+ (or 22.12+).

```bash
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173>. The app starts in **Demo** mode with two
historical runs.

### Talking to the real backend

1. Start the backend:

   ```bash
   cd src/backend
   .venv/bin/uvicorn app.main:app --reload --port 8000
   ```

2. Flip the **Demo / Live** switch in the top bar.

That's it. Vite proxies `/agents` and `/health` to `http://localhost:8000`, so
no CORS setup is needed locally. The agent picker then shows the live catalog.

For a deployed backend, set an absolute URL and enable CORS:

```bash
cp .env.example .env
# .env
VITE_API_BASE_URL=https://your-backend.example
VITE_USE_MOCK=false
npm run dev
```

The runtime mode is stored in `localStorage` (`mailroom.mode`) and can also be
forced with `?mode=live` or `?mode=demo`.

## Choosing an agent

The composer has an **Agent** row above the fields. It lists exactly what the
backend reports from `GET /agents`; each option's description is shown beside
the row. Emails are sent to that agent via
`POST /agents/{agent_name}/start`, and the run keeps track of which agent
handled it (shown in the header and sidebar).

The HR, IT and Procurement specialists are internal subagents of the
orchestrator. They are not top-level agents in the backend catalog, so they are
not directly selectable. To add a directly selectable specialist, add a new
top-level module in `src/agents`; it will appear in the picker automatically.

Everything about the contract — request shapes, polling, result parsing, and
limitations — is documented in [**API_CONTRACT.md**](API_CONTRACT.md).

## Backend API at a glance

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/agents` | List discovered agents |
| `POST` | `/agents/{agent_name}/start` | Start the selected agent |
| `GET` | `/agents/{run_id}/status` | Poll status/result |
| `POST` | `/agents/{run_id}/stop` | Stop a run |
| `POST` | `/agents/{run_id}/redirect` | Send a new instruction |

The backend keeps runs in memory and has no run-list endpoint, so the console
caches email envelopes and timelines in `localStorage`
(`mailroom.live.runs.v1`). Active runs are polled every 1.2 s. When a run
finishes, its LangGraph messages and tool calls are rendered into the timeline;
see `src/api/normalize.ts`.

All endpoint paths are centralized in
[`src/api/endpoints.ts`](src/api/endpoints.ts).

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
├── API_CONTRACT.md          # real backend contract + mapping notes
├── vite.config.ts           # Vite proxy to localhost:8000
├── src/
│   ├── api/
│   │   ├── client.ts        # live control-plane client + polling subscriber
│   │   ├── endpoints.ts     # all HTTP paths in one place
│   │   ├── normalize.ts     # backend run snapshots -> timeline events
│   │   ├── agents.ts        # offline fallback catalog
│   │   ├── mock.ts          # in-browser agent simulation
│   │   └── demoData.ts      # seeded runs + demo scenarios
│   ├── components/          # header, sidebar, timeline, composer, ...
│   ├── hooks/
│   │   ├── useMailroom.ts   # agents/runs state, polling, stop/redirect
│   │   └── useAutoGrow.ts
│   ├── lib/                 # run store reducer, status helpers, formatting
│   ├── App.tsx
│   ├── styles.css
│   └── types.ts             # Email / Run / Event / Agent / API types
└── ...
```

## Notes and assumptions

- The backend exposes only final results, not token-level or tool-level
  streaming. While a run is active the UI shows its status; tool cards and
  assistant messages are synthesized from the final graph state.
- The email envelope (from/to/subject/body) is browser-side metadata. The agent
  receives only the composed `message`.
- Redirects follow the backend semantics: they are delivered to the running
  agent and may be processed as follow-up turns.
- "Stop" is terminal. There is intentionally no resume button; send a new email
  to start a new run.
- The demo backend is a simulation only; it is not imported in live mode.
