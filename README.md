# 5uai

Tool layer for an email-driven internal support assistant. Incoming emails are
routed to one of three domains — **HR**, **IT** or **Procurement** — and each
domain exposes strongly-typed, LLM-ready tools.

There are no real integrations: HR and Procurement read mock JSON datasets and
IT actions that would affect the machine (reboot) are simulated.

## Project structure

```
datasets/
  employees.json            # 10 mock employees, used by HR
  procurement_items.json    # 5 mock catalogue items
src/
  base.py                   # LangChain StructuredTool subclass + registry
  data.py                   # Dataset loader
  agents/
    base.py                 # LangGraph agent base (project scaffold)
    default.py              # DefaultAgent with every tool, chooses dynamically
    router.py               # RouterAgent: DefaultAgent with complexity-based models
    orchestrator.py         # Planner/executor main agent with domain subagents
    _subagent.py            # Focused worker subagents used by the orchestrator
    prompts.py              # YAML prompt loader + dynamic tool catalogue
  templates/                # YAML system prompt fragments per domain
    orchestrator/           # Planner and synthesis prompts
    subagent/               # Worker prompt shared by domain subagents
  evaluate.py               # DeepEval answer and agent execution evaluation
  tools/
    __init__.py             # ALL_TOOLS + REGISTRY + per-namespace lookup
    hr/                     # get_employee_info, get_organigram, send_invoice, ...
    it/                     # get_system_version, get_system_state, reboot_pc, ...
    procurement/            # search_item, buy_item
tests/
  test_tools.py             # Registry, domain tools and LangGraph compatibility
  test_default_agent.py     # DefaultAgent prompt composition and tool wiring
  test_orchestrator.py      # Planning, validation and dependency ordering
  test_evaluate.py          # Wrapper tests + optional local DeepEval integration
```

## Tool catalogue

| Domain | Tool | Purpose |
| --- | --- | --- |
| `hr` | `get_employee_info` | Profile (role, department, manager, location) by id, email or name |
| `hr` | `get_organigram` | Full company reporting tree |
| `hr` | `send_invoice` | Mock invoice delivery to an employee or external email |
| `hr` | `get_employee_payroll` | Gross/net pay and payment status for a month |
| `hr` | `list_employees` | List everyone, optionally filtered by department |
| `it` | `get_system_version` | OS, release, architecture and hostname |
| `it` | `get_system_state` | CPU load, disk usage and overall health |
| `it` | `reboot_pc` | Simulated reboot, requires `confirm=true` |
| `it` | `get_update_instructions` | Step-by-step OS update guide |
| `procurement` | `search_item` | Free-text search over the 5-item catalogue |
| `procurement` | `buy_item` | Stock-checked mock order, returns total and order id |

## Usage

```python
from src.tools import REGISTRY

# Procurement example
matches = REGISTRY.invoke("search_item", {"query": "Logitech MX 3459"})
order = REGISTRY.invoke(
    "buy_item",
    {
        "item": matches["items"][0]["id"],
        "quantity": 1,
        "shipping_address": "Calle Mayor 1, Madrid",
        "invoice_recipient": "sara.lopez@5uai.com",
    },
)
invoice = REGISTRY.invoke(
    "send_invoice",
    {
        "recipient": "sara.lopez@5uai.com",
        "amount": order["total"],
        "description": f"Invoice for order {order['order_id']}",
    },
)

# HR example
payroll = REGISTRY.invoke(
    "get_employee_payroll",
    {"employee": "tom.becker@5uai.com", "month": "September"},
)

# IT example
state = REGISTRY.invoke("get_system_state")
```

Every tool is exposed as an OpenAI-compatible function schema, ready to be
passed to an LLM:

```python
schemas = REGISTRY.schemas("hr")      # only HR tools
all_schemas = REGISTRY.schemas()      # every tool
```

The registry validates required/unknown arguments and types before dispatching,
and surfaces domain errors as `ToolError` with user-friendly messages.

### LangGraph agents

Every tool is a native `langchain_core.tools.StructuredTool` subclass, so domain
tools can be assigned to `BaseAgent.tools` directly:

```python
from src.agents.base import BaseAgent
from src.tools import TOOLS_BY_NAMESPACE

class HRAgent(BaseAgent):
    name = "hr"
    description = "Handles HR questions."
    system_prompt = "You are the HR assistant..."
    model = "openai:gpt-5.5"
    tools = TOOLS_BY_NAMESPACE["hr"]
```

The argument schemas are generated as Pydantic models (with the parameter
descriptions used by the model), so LangGraph gets full runtime validation for
free. Validation errors and domain `ToolError`s are returned to the model as
tool output instead of crashing the graph. `langchain_tools("hr")` remains as a
convenience alias for `TOOLS_BY_NAMESPACE["hr"]`.

### DefaultAgent and prompt templates

`src/agents/default.py` provides a `DefaultAgent` that receives every tool in
`ALL_TOOLS` and decides dynamically which HR, IT or Procurement tool to call.

Its system prompt is assembled from `src/templates/*.yaml`. Each YAML file
contains a `prompt` fragment and an optional `order`; the agent concatenates them
and appends a tool catalogue generated from the live tools. Tool descriptions
are never hard-coded in YAML, so the prompt stays in sync with the registered
tool schemas.

To customize the agent's behavior, edit the relevant template:

```yaml
name: hr
order: 10
prompt: |
  ## HR
  Your HR guidance goes here...
```

### OrchestratorAgent

`src/agents/orchestrator.py` provides a dependency-aware main agent. It asks the
main model for a small structured `Plan`, assigns each step to a focused
`hr`, `it` or `procurement` subagent, and only starts a step when all ids in its
`depends_on` list have finished. Prerequisite results are passed into the
dependent subagent's task, and the main model writes the final reply from all
subtask results.

```python
from src.agents.orchestrator import OrchestratorAgent

agent = OrchestratorAgent()
print(agent.chat(
    "Check whether the mouse I ordered is in stock and, if it is, "
    "order one for Sara and send her the invoice."
))
```

Subagents are stateless and receive only their domain tools, keeping them
focused and cheap. By default they use the main model; set
`AGENT_SUBAGENT_MODEL` to a smaller model to keep the main agent as the more
capable planner/synthesizer:

```dotenv
AGENT_MODEL=claude-sonnet-5-5
AGENT_SUBAGENT_MODEL=claude-haiku-5-5
```

Planner and subagent prompts live in
`src/templates/orchestrator/` and `src/templates/subagent/`; the domain
fragments from the main `src/templates/` directory are reused by subagents.

### RouterAgent

`src/agents/router.py` uses the same `DefaultAgent` prompts and tools, but
selects the model from the task's complexity. Before each run an `LLM`
classifier labels the task as `low`, `medium` or `high`:

| Complexity | Model |
| --- | --- |
| `low` | `claude-haiku-5-5` |
| `medium` | `claude-sonnet-5-5` |
| `high` | `claude-opus-5-5` |

```python
from src.agents import RouterAgent

agent = RouterAgent()
answer = agent.chat("Check my payroll and then order a mouse.")
print(agent.active_complexity)  # "medium" or "high"
```

Conversation state is preserved when the complexity changes; only the compiled
graph is rebuilt with the newly selected model. Pass `complexity_models={...}`
to override the mapping, or `classifier=...` to supply a custom classifier.

### Agent evaluation

Install the optional evaluation dependency with
`python -m pip install -r requirements-eval.txt`. Configure the judge provider's
credentials (for example, `OPENAI_API_KEY` for an OpenAI judge), and pass a
configured `BaseAgent` instance:

```python
from src.evaluate import AgentEvaluator, EvaluationFailedError

# `agent` is your configured BaseAgent subclass instance.
evaluator = AgentEvaluator(agent, judge_model="gpt-5.4")
dataset = [
    {"task": "What is the capital of France?", "result": "Paris"},
]

try:
    results = evaluator.evaluate_dataset(
        dataset,
        threshold=7,
        contradiction_threshold=8,  # optional override for this criterion
        task_completion_threshold=8,
        tool_selection_threshold=8,
        grounding_threshold=9,
        instruction_compliance_threshold=9,
    )
except EvaluationFailedError as exc:
    # All entries are scored before a low score raises this exception.
    results = exc.results
    print(exc)
    raise
```

Use `evaluator.evaluate(dataset[0], threshold=7)` for a single entry. Each
result contains six metrics, each with `score`, `reason`, `threshold` and
`passed`. Use `result.metrics` to iterate over them, or access each by name:

| Metric | What a high score means | Evidence used |
| --- | --- | --- |
| `contradiction` | Few or no contradictions | Expected answer and actual answer |
| `completeness` | Required information is covered | Expected answer and actual answer |
| `task_completion` | The requested goals were achieved | Task, answer, tool calls and results |
| `tool_selection` | Appropriate tools were selected | Task, available tools, calls and optional expected tools |
| `grounding` | Claims are supported; no invented outcomes | Task, tool results and optional factual context |
| `instruction_compliance` | Instructions were followed in actions and the answer | Task, system prompt, additional instructions and execution |

All scores range from 1 to 10 and must be **at least** their respective
thresholds to pass. Scores are mapped from DeepEval's native 0–1 scale using
`1 + 9 * score`. Every metric accepts a separate `<metric_name>_threshold`,
including `completeness_threshold`.

Entries still require only `task` and `result`. You can optionally add:

```python
entry = {
    "task": "What was Tom Becker's net pay for September 2026?",
    "result": "EUR 3,406.00",
    "expected_tools": ["get_employee_payroll"],
    "instructions": ["Include the currency.", "Do not include bank details."],
}
result = evaluator.evaluate(entry, threshold=7)
print(result.task_completion.score, result.grounding.reason)
```

`expected_tools` lists required tool names. Omit it to judge tool choices
against the task and available tools; use `[]` to require no calls.
`instructions` accepts text or a list of strings and is appended to the task
sent to the agent. `context` accepts a list of factual evidence strings for
the judge; it is not sent to the agent.

`result` may be text or a JSON-serializable value. The judge may also be a custom
`DeepEvalBaseLLM` instance. The evaluator calls `agent.invoke()` and
`agent.extract_text()` to capture the answer and ordered messages, tool
arguments, call IDs, outputs, and error statuses. These are retained in
`result.execution`. Each task uses a fresh conversation thread; tool side
effects and shared long-term stores remain active. Agent/provider errors
propagate immediately.

All six checks use custom DeepEval
[G-Eval](https://deepeval.com/docs/metrics-llm-evals) criteria. The four execution
checks do not receive the expected answer and do not require DeepEval tracing
or an upload. Action completion is judged from recorded tool results, which
does not independently verify external system state. Simulated actions are
identified as simulations rather than real-world successes.

## Evaluation datasets

The `datasets` directory contains 100 email-style evaluation cases:

| File | Cases | Required tool groups |
| --- | --- | --- |
| `hr.jsonl` | 25 | HR only |
| `it.jsonl` | 25 | IT only |
| `procurement.jsonl` | 25 | Procurement only |
| `combined.jsonl` | 25 | Multiple groups |

Each JSONL line contains `task`, `result`, `complexity` and `tools`. The sender
in `task` identifies the employee for requests about “my” profile, payroll or
manager. `result` includes exact, deterministic order and invoice IDs, fixed
catalogue item IDs, and runtime criteria for live IT diagnostics. Payroll cases
use explicit historical periods.

Mock action IDs use a SHA-256 digest of normalized action details, prefixed
with `ORD-` or `INV-`. They stay the same across calls, processes and dates.
Orders use the resolved item ID, quantity, unit price, currency and delivery
address (ignoring address casing and repeated whitespace). Invoice routing
does not change the purchase ID. Invoices use the resolved recipient email,
rounded amount, currency and description (ignoring repeated whitespace).
Invoice tasks specify an exact description so the reference ID is unambiguous.
Changing these action details changes the corresponding ID. Timestamps,
delivery estimates and live IT diagnostics still reflect the current runtime.

`complexity` is `low` for straightforward single-tool requests and `medium`
for multiple calls, dependent actions, or clarification. `tools` lists distinct
expected tool names in a valid execution order; a tool can be called more than
once. These labels describe a reference approach, allowing equivalent valid
tool sequences. Pass `tools` as `expected_tools` when using the evaluator's
tool selection judge. `complexity` is dataset metadata.

Combined cases include 10 HR/Procurement, 5 HR/IT, 5 IT/Procurement and 5 using
all three groups. Coverage includes successful actions, stock boundaries,
missing records, ambiguous items, invalid inputs and reboot confirmation.
Invoices, purchases and reboots are simulated, and IT diagnostics describe
the machine running the assistant. Cases are independent; the mock purchase
tool does not decrement catalogue stock.

## Benchmark agents

`src/metrics.py` runs the JSONL evaluation datasets against selected agents,
judges each execution with `AgentEvaluator`, and writes artifacts under
`metrics/<run_id>/`. Install `requirements.txt` and `requirements-eval.txt`,
configure the agents' `AGENT_*` variables and the judge provider's credentials,
then run:

```bash
python -m src.metrics --list-agents
python -m src.metrics \
  --agents default topic orchestrator \
  --judge-model gpt-5.4 \
  --samples 5 --pass-k 1 3 5 \
  --concurrency 4
```

All four JSONL datasets run by default. To select a subset, add
`--datasets hr procurement` (names, filenames and JSONL paths are accepted).
Use `--difficulties low medium`, `--limit 2` for a maximum of two selected
cases **per dataset**, or `--model openai:gpt-5.5` to pass a model to each
agent (routing agents may still select worker models).
`python src/metrics.py` also works. Judge models can instead be selected
with `EVAL_JUDGE_MODEL` in the environment or `.env`.
Claude judges use LiteLLM, included in `requirements-eval.txt`; for example,
`--judge-model claude-opus-5-5` with the judge provider's credentials configured.
The runner initializes the judge before creating the run directory or invoking
agents. Missing dependencies and invalid judge setup exit once with a clear
error, rather than producing the same setup failure for every sample. This
startup check does not send model requests or verify remote credentials.

A sample passes when **all six** evaluator scores meet `--threshold` (default
7/10). Per-metric options such as `--grounding-threshold 9` override it.
Dataset `tools` become `expected_tools`; difficulty comes from `complexity`.
Each sample creates a fresh agent instance and conversation. Shared external
stores and module-level tool state are not reset.
`--concurrency N` runs up to N samples in parallel across the selected work;
each slot includes agent execution and judging. It defaults to 1 (sequential).
Each sample has its own evaluator and token recorder. JSONL records are written
as samples finish, so their order can differ from dataset order; the agent,
case ID and attempt identify each record. Summaries and charts retain dataset
task order. Concurrency is recorded in `summary.json`.

For each task, pass@k is estimated as `1 - C(n-c,k)/C(n,k)`, where `n` is the
number of samples and `c` the number passing. These estimates are averaged
across tasks; `k` must not exceed `--samples`. Agent or judge errors count as
unsuccessful samples and are also reported separately. Runs continue after
these errors and exit 1. Low scores alone exit 0; add `--fail-on-failure` to
exit 1 for low scores too. Invalid arguments exit 2. Ctrl-C saves completed
samples and partial charts, then exits 130; partial pass@k summaries report
how many tasks had enough samples for each k.
For concurrent runs, Ctrl-C stops new work and waits for active samples to
finish before saving the partial summary, including their tokens and costs.

Artifacts include:

| File | Contents |
| --- | --- |
| `traces.jsonl` | One record per execution: task, reference, answer, ordered execution evidence, judge scores/reasons, latency, thread ID, model calls, token usage, estimated cost and errors |
| `summary.json` | Per-agent results overall and by difficulty, dataset and task; pass rates, pass@k, mean scores, input/output/total tokens, and total estimated costs |
| `chart.png` | Agent comparisons for pass rates, pass@k, judge scores, tokens and costs |
| `tokens_by_task.png` | Side-by-side agent token comparisons for every task, averaged over that task's samples |

Token accounting observes LangChain model calls during the agent's invocation,
including the topic classifier, orchestrator planner/synthesis and subagents.
It excludes evaluation judge calls. Each trace records input, output and total
tokens per call and per execution. The summary records sums and per-execution
means for each task and group, plus usage coverage. Missing usage is `null`;
partial token totals are flagged through `complete` and coverage counts.

To calculate costs, supply your provider's prices per million tokens. A
`--pricing` JSON file supports different models and cached input rates:

```json
{
  "your-model-id": {
    "input_per_million": 1.0,
    "output_per_million": 4.0,
    "cached_input_per_million": 0.1
  },
  "*": {"input_per_million": 1.0, "output_per_million": 4.0}
}
```

These are illustrative prices. Model keys must match the provider model IDs
in `traces.jsonl` → `tokens.calls[].model`; `*` supplies fallback rates.
Cached input uses the ordinary input rate when no cached rate is supplied.
Alternatively, supply one pair of fallback rates for all models:

```bash
python -m src.metrics --agents default topic orchestrator \
  --judge-model gpt-5.4 --samples 3 --pass-k 1 3 \
  --input-cost-per-million 1.0 --output-cost-per-million 4.0 \
  --currency USD --run-id comparison
# For different model rates, replace the two cost flags with:
# --pricing path/to/prices.json
```

`summary.json` → `agents.<name>.overall.cost.total_cost` is the estimated cost
of **all task executions and samples** for that agent. Each `by_task` entry
also has total and mean cost. Costs exclude judge calls and use your supplied
rates, without fetching or assuming provider prices. Missing rates or usage
make `total_cost` null; `known_cost` retains any priced subtotal. Per-execution
cost means include only executions with complete costs. Use coverage counts
when comparing agents. Existing run directories are never overwritten.

## Known limitations

- `send_invoice`, `buy_item` and `reboot_pc` are simulations; they do not send
  email, place real orders or restart the machine.
- IT tools only see the machine running the assistant, not the user's laptop.
- There is no email ingestion/routing layer yet. This repository provides the
  tools such an orchestrator would call.

## Tests

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Requires Python 3.10+ and the dependencies in `requirements.txt`. The DeepEval
integration test uses a local test judge and is skipped when DeepEval is not
installed; no tests require API keys or paid model calls.
