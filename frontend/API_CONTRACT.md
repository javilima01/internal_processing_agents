# Agent Console API Contract

This is the contract the React console expects from the FastAPI backend. It is
deliberately small: one inbox endpoint, one run timeline, a status endpoint,
two controls (stop / redirect), and one SSE stream per run.

If the backend routes differ, only `src/api/endpoints.ts` needs to change.
Responses are normalized defensively (snake_case or camelCase, optional
wrappers such as `{ "run": ... }`), but the shapes below are the recommended
canonical form.

- Default base URL: `http://localhost:8000`
- Configurable with `VITE_API_BASE_URL`
- All payloads are JSON, except the event stream (`text/event-stream`)

## CORS

The dev UI runs on `http://localhost:5173`. Add this to the FastAPI app:

```python
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

## Core model

```ts
status = "queued" | "running" | "waiting" | "stopped" | "completed" | "error"

Email {
  id: string
  from: string
  to: string
  subject: string
  body: string
  created_at: string        // ISO-8601
}

Run {
  id: string
  status: status
  email: Email
  created_at: string
  updated_at: string
  events: Event[]           // chronological timeline
}
```

Only `queued`, `running` and `waiting` are considered active. Redirect is only
offered for active runs; stop is available while active.

### Event variants

Every event has `id`, `at` (ISO-8601) and `type`.

```jsonc
// Agent started/finished, waiting, or stopped.
{ "id": "evt_1", "at": "...", "type": "status", "status": "running",
  "detail": "Reading the email" }

// A complete agent message. `streaming` is optional (default false).
{ "id": "msg_1", "at": "...", "type": "agent_message",
  "content": "On it — pulling up your payroll record.", "streaming": false }

// Tool started, then updated with the same call_id when it finishes.
{ "id": "evt_2", "at": "...", "type": "tool_call", "call_id": "call_1",
  "name": "get_employee_payroll",
  "arguments": { "employee": "EMP-004", "month": "2026-09" },
  "state": "running" }

{ "id": "evt_3", "at": "...", "type": "tool_call", "call_id": "call_1",
  "name": "get_employee_payroll", "arguments": {},
  "state": "ok", "result": { "status": "paid", "net": 3537 } }

// The user steered the agent.
{ "id": "evt_4", "at": "...", "type": "redirect",
  "content": "Keep it short and skip the invoice." }

// A non-fatal or fatal runtime error worth showing in the timeline.
{ "id": "evt_5", "at": "...", "type": "error",
  "message": "The payroll service timed out." }
```

Notes:

- `tool_result` events are also accepted for tool completions. They must carry
  the matching `call_id`; the UI merges them into the existing tool card.
- `result` can be any JSON value; objects are pretty-printed in the UI.
- Extra event types are ignored gracefully.
- Event ids make status/redirect/error events idempotent when SSE reconnects.
  Tool results are merged by `call_id`; messages by message `id`.

## Endpoints

### `POST /api/agent/emails`

Send an email into the simulated inbox. This creates and starts a run.

Request:

```json
{
  "from": "marta.silva@5uai.example",
  "to": "agent@5uai.example",
  "subject": "Where is my September payroll?",
  "body": "Hi — my September salary hasn't landed yet. Employee ID EMP-004."
}
```

Response `201`:

```json
{
  "email": { "...": "the stored email" },
  "run": { "...": "a full Run snapshot, usually status queued/running" }
}
```

The result's `run.id` is used to select and stream the conversation. If the run
is already active in the response, the UI also subscribes immediately.

### `GET /api/agent/runs`

Returns known runs, newest first, for the sidebar.

```json
{ "runs": [ { "...": "Run" } ] }
```

The list may omit `events` to stay lightweight; the UI hydrates the selected
run with `GET /api/agent/runs/{id}` and preserves events it already has.

### `GET /api/agent/runs/{run_id}`

Returns one full `Run` (with the whole event timeline). Used when a conversation
is opened, after SSE reconnects, and as the polling fallback.

The response may be the run itself or `{ "run": Run }`.

### `GET /api/agent/status`

Lightweight agent status for the sidebar control card.

```json
{
  "status": "running",
  "run_id": "run_123",
  "activity": "Calling get_employee_payroll",
  "updated_at": "2026-12-10T17:42:11.000Z"
}
```

`{ "status": "idle", "run_id": null }` when nothing is being processed. The UI
falls back to deriving status from runs if this endpoint is unavailable.

### `POST /api/agent/runs/{run_id}/stop`

Stops the run. Return the updated full run (or `{ "run": Run }`):

```json
{
  "run": {
    "...": "Run",
    "status": "stopped",
    "events": [
      "...",
      { "id": "evt_stop", "at": "...", "type": "status",
        "status": "stopped", "detail": "Stopped by you" }
    ]
  }
}
```

If the run already finished, return its current snapshot (idempotent) or `409`.

### `POST /api/agent/runs/{run_id}/redirect`

Deliver a mid-run instruction to the agent. Only valid while the run is active.

Request:

```json
{ "message": "Skip the invoice — just ask my manager first." }
```

Response — the updated full run (or `{ "run": Run }`) including a `redirect`
event for the new instruction. The agent should also acknowledge it with an
`agent_message` or adjust the next step.

`409 Conflict` (with a JSON `detail`) is fine if the run already finished; the
UI surfaces the message.

### `GET /api/agent/runs/{run_id}/events` — SSE

Server-Sent Events stream for one run. Set:

```http
Content-Type: text/event-stream
Cache-Control: no-cache
X-Accel-Buffering: no
```

Each event uses the event type as the SSE event name:

```text
event: status
data: {"id":"evt_1","at":"2026-12-10T17:42:11Z","type":"status","status":"running","detail":"Reading the email"}

event: agent_message
data: {"id":"msg_1","at":"2026-12-10T17:42:12Z","type":"agent_message","content":"On it — pulling up the payroll record."}

event: tool_call
data: {"id":"evt_2","at":"2026-12-10T17:42:13Z","type":"tool_call","call_id":"call_1","name":"get_employee_payroll","arguments":{"employee":"EMP-004"},"state":"running"}

event: tool_call
data: {"id":"evt_3","at":"2026-12-10T17:42:14Z","type":"tool_call","call_id":"call_1","state":"ok","result":{"status":"paid"}}

event: status
data: {"id":"evt_4","at":"2026-12-10T17:42:15Z","type":"status","status":"completed","detail":"Reply sent"}
```

Accepted event names: `status`, `agent_message`, `assistant_message`,
`agent_message_delta` (optional token streaming), `tool_call`, `tool_result`,
`redirect`, `error`, `done`, `run_update`/`snapshot` (payload may be a full
run), and the generic `message` event with a `type` field in the JSON.

Replaying already-sent status/tool/redirect/error events on reconnect is safe:
the UI dedupes them by id and merges tools by `call_id`. Prefer not to replay
token deltas after reconnecting — send a final full `agent_message` (or a
`snapshot` event) instead, otherwise tokens can be duplicated. The client's
polling fallback (every 3s after an SSE error) also hydrates full snapshots.

## Example FastAPI skeleton

```python
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI()

class EmailIn(BaseModel):
    sender: str = Field(default="you@5uai.example", alias="from")
    to: str = "agent@5uai.example"
    subject: str = ""
    body: str = ""

    model_config = {"populate_by_name": True}

class RedirectIn(BaseModel):
    message: str

# POST /api/agent/emails          -> {"email": ..., "run": ...}
# GET  /api/agent/runs           -> {"runs": [...]}
# GET  /api/agent/runs/{id}      -> Run
# GET  /api/agent/status         -> {"status": ..., "run_id": ..., "activity": ...}
# POST /api/agent/runs/{id}/stop -> {"run": ...}
# POST /api/agent/runs/{id}/redirect -> {"run": ...}
# GET  /api/agent/runs/{id}/events -> StreamingResponse(media_type="text/event-stream")
```

## Client behavior that the backend can rely on

- One SSE connection per active run (including background runs), so the
  sidebar statuses stay live.
- `GET /api/agent/runs/{id}` on conversation open and as a polling fallback
  every 3s after an SSE error.
- `GET /api/agent/runs` + `GET /api/agent/status` every 7s in live mode.
- Redirect / stop requests wait for the JSON response; failures are shown as a
  dismissible notice and drafts are kept.
