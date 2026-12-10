# Agent Console ↔ Backend Contract

The React console talks to the FastAPI control plane in `src/backend`. It does
not hardcode agent names: the picker is populated from `GET /agents`, so every
agent module discovered in `src/agents` appears automatically.

- Default backend: `http://localhost:8000`
- Local dev: Vite proxies `/agents` and `/health` (see `vite.config.ts`), so no
  CORS is required while developing.
- Deployed: set `VITE_API_BASE_URL=https://your-backend.example` and enable
  CORS there.

## Choosing an agent

`GET /agents` returns the discovered top-level agents:

```json
[
  {
    "name": "default",
    "description": "General internal-support agent that handles HR, IT and Procurement requests and selects tools dynamically.",
    "source": "default.py"
  },
  {
    "name": "orchestrator",
    "description": "Main internal-support agent that plans multi-step requests, delegates subtasks to focused HR, IT or Procurement subagents, and combines the results.",
    "source": "orchestrator.py"
  },
  {
    "name": "router",
    "description": "General internal-support agent that classifies each task as low, medium or high complexity and runs the default agent with a matching model.",
    "source": "router.py"
  },
  {
    "name": "topic",
    "description": "General internal-support agent that classifies each task by topic and exposes only the HR, IT or Procurement tools it needs.",
    "source": "topic.py"
  }
]
```

The composer renders these as an **Agent** picker and remembers the last choice
in `localStorage` (`mailroom.agent`). Sending an email calls the selected agent's
start endpoint. The response's `agent` field is stored on the run and shown in
the chat header and sidebar.

> The HR, IT and Procurement specialists in `src/agents/_subagent.py` are
> internal helpers used by the orchestrator. They are not exposed by the
> backend catalog, so they are not selectable directly. Add a top-level module
> to `src/agents` if you want a directly selectable specialist.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Health check |
| `GET` | `/agents` | List discoverable agents |
| `POST` | `/agents/{agent_name}/start` | Start the selected agent |
| `GET` | `/agents/{run_id}/status` | Poll a run's status/result |
| `POST` | `/agents/{run_id}/stop` | Stop a running agent |
| `POST` | `/agents/{run_id}/redirect` | Send a new instruction |

### Start an agent

The console turns the email into a self-contained task message:

```text
You received this email in the internal support inbox.
From: marta.silva@5uai.example
To: agent@5uai.example
Subject: Where is my September payroll?

Hi — my September salary hasn't landed yet. Employee ID EMP-004.
```

Then it posts:

```http
POST /agents/router/start
Content-Type: application/json

{
  "parameters": {
    "message": "You received this email in the internal support inbox.\nFrom: ...\n\nHi — ..."
  }
}
```

Only `message` is sent. LangGraph agents reject unknown parameters, so the
email envelope (from/to/subject/body) is kept locally by the console instead of
being forwarded as extra keys.

Response (`202`):

```json
{
  "id": "6c2f...",
  "agent": "router",
  "status": "running",
  "parameters": { "message": "..." },
  "result": null,
  "error": null,
  "redirects": [],
  "created_at": "2026-12-10T17:30:00Z",
  "started_at": "2026-12-10T17:30:00Z",
  "finished_at": null
}
```

The UI creates its own email envelope (`mail_...`) and links it to this run id.

### Poll status

`GET /agents/{run_id}/status` returns the same run shape. The console polls
every 1.2 s while a run is active (pending/running). Terminal statuses:
`completed`, `failed`, `stopped`.

This is the only progress channel the backend exposes today. There is no SSE
endpoint, no run-list endpoint, and no intermediate tool-call stream. The
console caches runs (including emails and synthesized timelines) in
`localStorage` under `mailroom.live.runs.v1`, because the backend loses its
in-memory run store on restart.

### Stop

```http
POST /agents/{run_id}/stop
```

Returns the updated run. The console only offers **Stop** while the run is
active; a `409` from the backend is surfaced as a dismissible notice.

### Redirect

```http
POST /agents/{run_id}/redirect
Content-Type: application/json

{ "instruction": "Skip the equipment detail — just tell me who my manager is." }
```

Returns the updated run including the new entry in `redirects`. The timeline
shows redirects and the follow-up answer once the run completes.

## How results become a timeline

The backend returns no event log, so the console synthesizes one from the run
snapshot:

1. A status marker from `started_at`.
2. One redirect bubble per entry in `redirects`.
3. On completion, the final graph state is parsed:
   - `result.text` becomes the agent's reply.
   - `result.messages` is scanned for assistant messages and `tool_calls`.
   - Tool calls are matched to `tool` messages via `tool_call_id` and rendered
     as expandable tool cards with arguments and results.
   - Human and system messages are skipped (the email card already shows them).
   - Generic agents whose result has no messages/text get a pretty-printed JSON
     reply.
4. A final completed/failed/stopped status marker.

Consequences:

- Tool calls and intermediate assistant messages appear when the run finishes,
  not token-by-token.
- Redirect acknowledgements are rendered as assistant messages only if the
  agent's returned state includes them.
- If the backend restarts and a cached active run 404s, the UI marks it
  "Run unavailable" instead of polling forever.

## CORS

For local development the Vite proxy means no CORS middleware is needed. For a
deployed frontend, add:

```python
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://your-frontend.example"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

## Adjusting routes

All paths live in [`src/api/endpoints.ts`](src/api/endpoints.ts). If the backend
changes its routes, that is the only frontend file that needs updating. The
mapper that turns backend run snapshots into the console's timeline lives in
[`src/api/normalize.ts`](src/api/normalize.ts).
