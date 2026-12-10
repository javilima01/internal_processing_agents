# 5uai backend

FastAPI control plane for starting, inspecting, redirecting and stopping the
agents in `src/agents`.

The project uses a small hexagonal architecture:

```text
                 inbound adapter
                (FastAPI routers)
                        |
                        v
                 application layer
             (AgentService + ports)
                   /          \
                  v            v
          domain entities   outbound adapters
           and errors       (filesystem catalog, asyncio runtime,
                             in-memory repository)
```

Dependencies point inward: the API and adapters depend on the application
layer, the application layer depends on its own ports and the domain, and the
domain depends on nothing else.

## Layout

```text
src/backend/
├── app/
│   ├── domain/                       # AgentRun, AgentStatus, domain errors
│   ├── application/
│   │   ├── ports/                    # interfaces the use cases depend on
│   │   └── services/agent_service.py # use cases
│   ├── adapters/
│   │   ├── inbound/http/             # FastAPI routes, schemas, error mapping
│   │   └── outbound/
│   │       ├── agents/               # discovery + agent adapters
│   │       ├── persistence/          # in-memory run repository
│   │       └── runtime/              # asyncio executor + control session
│   ├── bootstrap.py                  # composition root
│   └── main.py                       # app factory
├── tests/
├── pyproject.toml
└── README.md
```

## Run it

Requires Python 3.11+.

```bash
cd src/backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
# Install the agents' own dependencies to load the LangGraph agents.
pip install -r ../../requirements.txt
uvicorn app.main:app --reload --port 8000
```

OpenAPI docs are available at <http://localhost:8000/docs>.

The backend discovers agents in `src/agents` by default. Override the location
with `AGENTS_DIR`:

```bash
AGENTS_DIR=/path/to/agents uvicorn app.main:app --reload
```

The agent modules themselves are imported dynamically, so the Python
environment also needs the dependencies those agents use. In particular, agents
that inherit from `src.agents.base.BaseAgent` require `langchain` and
`langgraph`; this backend does not import them unless an agent does.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Health check |
| `GET` | `/agents` | List agents discovered in the agents folder |
| `POST` | `/agents/{agent_name}/start` | Start an agent with parameters |
| `GET` | `/agents/{run_id}/status` | Get the status/result of a run |
| `POST` | `/agents/{run_id}/stop` | Stop a running agent |
| `POST` | `/agents/{run_id}/redirect` | Send a new instruction to a running agent |

`run_id` is the `id` returned when an agent is started. Agent names come from
`GET /agents`. For modules that define a single agent, the source module stem
(for example `hr_agent`) is also accepted as an alias.

### Example

```bash
# List agents
curl -s http://localhost:8000/agents

# Start an agent
curl -s -X POST http://localhost:8000/agents/default/start \
  -H 'content-type: application/json' \
  -d '{"parameters": {"message": "How many vacation days do I have?"}}'

# Inspect it
curl -s http://localhost:8000/agents/<run_id>/status

# Give it a new instruction while it is running
curl -s -X POST http://localhost:8000/agents/<run_id>/redirect \
  -H 'content-type: application/json' \
  -d '{"instruction": "Focus on the 2025 policy instead."}'

# Stop it
curl -s -X POST http://localhost:8000/agents/<run_id>/stop
```

A run response looks like:

```json
{
  "id": "6c2f...",
  "agent": "default",
  "status": "running",
  "parameters": {"message": "How many vacation days do I have?"},
  "result": null,
  "error": null,
  "redirects": [],
  "created_at": "2026-12-10T17:30:00Z",
  "started_at": "2026-12-10T17:30:00Z",
  "finished_at": null
}
```

Statuses are `pending`, `running`, `completed`, `failed` and `stopped`.

Expected failures use normal HTTP codes:

- `404`: unknown agent or unknown run id
- `409`: stop/redirect on a finished run, or redirect not supported by the agent
- `422`: invalid request body or an agent module that cannot be loaded
- `500`: the agent failed to start/execute

## Adding an agent

Every `*.py` file directly inside the agents folder is imported and inspected.
`base.py` and files starting with `_` are ignored. A module can define more than
one agent.

### LangGraph `BaseAgent` subclasses (preferred)

```python
from src.agents.base import BaseAgent

class HRAgent(BaseAgent):
    name = "hr"
    description = "Answers HR policy and employee questions."
    system_prompt = "You are the HR assistant. Be concise and accurate."
    model = "openai:gpt-5.5"
    tools = []
```

Start it with:

```json
{
  "parameters": {
    "message": "How many vacation days do I have?",
    "thread_id": "optional-conversation-id",
    "context": {},
    "config": {}
  }
}
```

For this contract the adapter calls `ainvoke(...)` (or `invoke(...)` when only
the sync method exists). `message`, `input` or `prompt` supplies the input; if
none of those keys is present, the whole `parameters` object is passed as a
graph state dict. `thread_id`, `config` and `context` are optional.

Redirects for these agents are queued and executed as follow-up turns on the
same conversation thread after the current graph invocation finishes, so the
agent keeps its LangGraph memory. Stop cancels the underlying asyncio task.

### Generic agents

A plain class with a `run` method works too:

```python
class EchoAgent:
    name = "echo"
    description = "Echoes its parameters."

    async def run(self, parameters):
        return {"echo": parameters}
```

To receive redirects live, accept the `session` argument:

```python
class ResearchAgent:
    name = "research"
    description = "Research assistant that can change direction."

    async def run(self, parameters, session):
        topic = parameters["topic"]
        while True:
            instruction = await session.receive_instruction()
            if instruction is None:
                break
            topic = instruction
        return {"topic": topic}
```

Optional hooks:

```python
def redirect(self, instruction: str) -> None:
    # Called only when run() does not accept a session.
    ...

def stop(self) -> None:
    # Best-effort cleanup before the task is cancelled.
    ...
```

Both hooks may be async. Synchronous `run` methods are executed in a worker
thread so they do not block the event loop, but async implementations are
recommended because a cancelled thread cannot be forcibly stopped.

### Explicit exports

Instead of scanning classes, a module can export:

```python
AGENT = MyAgent                 # class
# or
def create_agent():             # zero-argument factory
    return MyAgent()
```

Optional metadata: `AGENT_NAME`, `DESCRIPTION`, and class attributes `name` and
`description`.

## Notes on architecture

- **Ports** live in `app/application/ports`. `AgentCatalogPort`,
  `AgentExecutorPort` and `AgentRunRepositoryPort` are implemented by
  `FileSystemAgentCatalog`, `AsyncioAgentExecutor` and
  `InMemoryAgentRunRepository` respectively.
- **Run state is in memory** and is lost on restart. Swap
  `InMemoryAgentRunRepository` for a database adapter in `bootstrap.py` without
  changing the service. The asyncio executor is single-process; multiple
  workers would need a shared run store and a task-owning worker.
- **Agent-specific concerns** (LangGraph objects, message serialization,
  `ainvoke` vs `run`, redirect delivery) are contained in
  `app/adapters/outbound/agents`.

## Tests

```bash
cd src/backend
pytest
ruff check app tests
```
