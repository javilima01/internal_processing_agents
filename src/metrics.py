"""Run dataset benchmarks: ``python -m src.metrics --help``.

A passing sample meets every threshold in :mod:`src.evaluate`. pass@k is
the per-task estimate 1 - C(n-c, k)/C(n, k), averaged across tasks, where n
is the number of samples and c the number passing. Execution/judge errors
count as unsuccessful samples and are also reported separately.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import inspect
import json
import math
import os
import pkgutil
import re
import sys
import threading
import time
import traceback
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.tracers.context import register_configure_hook

# Support both `python src/metrics.py` and `python -m src.metrics`.
WORKSPACE = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(WORKSPACE))

from src.agents.base import BaseAgent  # noqa: E402 -- direct-script path setup above
from src.evaluate import (  # noqa: E402
    METRIC_NAMES,
    AgentEvaluator,
    EvaluationFailedError,
)

_usage_callback: ContextVar[Any] = ContextVar("benchmark_usage_callback", default=None)
register_configure_hook(_usage_callback, inheritable=True)


class _ModelCallRecorder(BaseCallbackHandler):
    """Observe nested model calls even when an agent discards their metadata."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.tools: dict[str, dict[str, Any]] = {}
        self.seen: set[str] = set()
        self.lock = threading.Lock()

    def on_llm_end(self, response: Any, *, run_id: Any, **kwargs: Any) -> None:
        with self.lock:
            if str(run_id) in self.seen:
                return
            self.seen.add(str(run_id))
            # One response is one billed model call. Current agents request a
            # single generation. Provider totals are the fallback for metadata.
            generation = response.generations[0][0]
            message = getattr(generation, "message", None)
            metadata = dict(getattr(message, "response_metadata", None) or {})
            output = response.llm_output or {}
            record = {
                "type": "ai",
                "id": str(run_id),
                "content": getattr(message, "content", getattr(generation, "text", "")),
                "tool_calls": getattr(message, "tool_calls", []),
                "usage_metadata": getattr(message, "usage_metadata", None),
                "response_metadata": {**output, **metadata},
            }
            self.messages.append(record)
            self.events.append(record)

    def on_llm_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        with self.lock:
            if str(run_id) not in self.seen:
                self.seen.add(str(run_id))
                self.messages.append(
                    {
                        "type": "ai",
                        "id": str(run_id),
                        "content": "",
                        "error": f"{type(error).__name__}: {error}",
                    }
                )

    def on_tool_start(
        self,
        serialized: Any,
        input_str: str,
        *,
        run_id: Any,
        tool_call_id: str | None = None,
        **kwargs: Any,
    ) -> None:
        with self.lock:
            self.tools[str(run_id)] = {
                "type": "tool",
                "name": (serialized or {}).get("name"),
                "tool_call_id": tool_call_id,
            }

    def on_tool_end(self, output: Any, *, run_id: Any, **kwargs: Any) -> None:
        with self.lock:
            record = self.tools.pop(str(run_id), {"type": "tool"})
            record.update(AgentEvaluator._execution_messages({"messages": [output]})[0])
            record.setdefault("content", output)
            record.setdefault("status", "success")
            self.events.append(record)

    def on_tool_error(
        self, error: BaseException, *, run_id: Any, **kwargs: Any
    ) -> None:
        with self.lock:
            record = self.tools.pop(str(run_id), {"type": "tool"})
            record.update(content=f"{type(error).__name__}: {error}", status="error")
            self.events.append(record)


def discover_agents() -> dict[str, type[BaseAgent]]:
    """Find concrete BaseAgent subclasses defined under src/agents."""
    agents = {}
    for info in pkgutil.iter_modules([str(WORKSPACE / "src" / "agents")]):
        if info.name.startswith("_") or info.name == "base":
            continue
        module = importlib.import_module(f"src.agents.{info.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if (
                cls.__module__ != module.__name__
                or cls is BaseAgent
                or not issubclass(cls, BaseAgent)
                or inspect.isabstract(cls)
                or cls.__name__.startswith("_")
            ):
                continue
            name = cls.name or cls.__name__
            if name in agents and agents[name] is not cls:
                raise ValueError(f"Duplicate agent name: {name!r}")
            agents[name] = cls
    return agents


def resolve_agents(
    names: Sequence[str],
    available: Mapping[str, type[BaseAgent]],
) -> dict[str, type[BaseAgent]]:
    selected = {}
    for name in names:
        matches = {
            key: cls
            for key, cls in available.items()
            if name.casefold()
            in {
                key.casefold(),
                cls.__name__.casefold(),
                cls.__module__.rsplit(".", 1)[-1].casefold(),
            }
        }
        if len(matches) != 1:
            raise ValueError(
                f"Unknown or ambiguous agent {name!r}. Available: "
                + ", ".join(sorted(available))
            )
        selected.update(matches)
    return selected


def load_cases(
    datasets: Sequence[str] | None,
    *,
    difficulties: Sequence[str] | None = None,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read and validate all selected input before executing any agents."""
    dataset_dir = WORKSPACE / "datasets"
    paths = []
    for value in datasets or sorted(str(p) for p in dataset_dir.glob("*.jsonl")):
        path = Path(value)
        if not path.is_file():
            path = dataset_dir / value
        if not path.is_file() and not path.suffix:
            path = path.with_suffix(".jsonl")
        path = path.resolve()
        if path.suffix != ".jsonl" or not path.is_file():
            raise ValueError(f"Dataset must be an existing JSONL file: {value}")
        if path not in paths:
            paths.append(path)

    cases, sources = [], []
    for path in paths:
        label = (
            str(path.relative_to(dataset_dir))
            if path.is_relative_to(dataset_dir)
            else str(path)
        )
        selected = 0
        content = path.read_bytes()
        for line_number, line in enumerate(content.decode("utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
                if not isinstance(entry, dict):
                    raise ValueError("each line must contain a JSON object")
                entry = dict(entry)
                if "expected_tools" not in entry and "tools" in entry:
                    entry["expected_tools"] = entry["tools"]
                AgentEvaluator._validate_entry(entry)
                difficulty = entry.get("complexity", "unknown")
                if not isinstance(difficulty, str) or not difficulty.strip():
                    raise ValueError("complexity must be a nonempty string")
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc
            if difficulties and difficulty not in difficulties:
                continue
            if limit is not None and selected >= limit:
                continue
            cases.append(
                {
                    "case_id": f"{label}:{line_number}",
                    "dataset": label,
                    "dataset_path": str(path),
                    "line": line_number,
                    "difficulty": difficulty,
                    "entry": entry,
                }
            )
            selected += 1
        sources.append(
            {
                "path": str(path),
                "sha256": hashlib.sha256(content).hexdigest(),
                "selected_cases": selected,
            }
        )
    if not cases:
        raise ValueError(
            "No evaluation cases match the selected datasets and difficulties."
        )
    return cases, sources


def estimate_pass_at_k(n: int, c: int, k: int) -> float:
    """Probability of at least one passing sample in k draws without replacement."""
    if not 0 <= c <= n or not 1 <= k <= n:
        raise ValueError("pass@k requires 0 <= c <= n and 1 <= k <= n")
    if n - c < k:
        return 1.0
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


def collect_token_usage(state: Any) -> dict[str, Any]:
    """Sum agent model calls, preferring LangChain's normalized usage metadata.

    Provider metadata is a fallback, never an additional count. Judge usage is
    deliberately excluded. Missing usage remains null, with explicit coverage.
    """
    calls = []
    for message in state.get("messages", []) if isinstance(state, Mapping) else []:

        def field(name: str, default: Any = None, *, message: Any = message) -> Any:
            return (
                message.get(name, default)
                if isinstance(message, Mapping)
                else getattr(message, name, default)
            )

        if field("type") != "ai" and field("role") != "assistant":
            continue
        response = field("response_metadata") or {}
        usage = (
            field("usage_metadata")
            or response.get("token_usage")
            or response.get("usage")
            or {}
        )
        counts = {}
        for name, alias in (
            ("input_tokens", "prompt_tokens"),
            ("output_tokens", "completion_tokens"),
            ("total_tokens", "total_tokens"),
        ):
            value = usage.get(name, usage.get(alias))
            counts[name] = (
                value
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0
                else None
            )
        if counts["total_tokens"] is None and all(
            counts[n] is not None for n in ("input_tokens", "output_tokens")
        ):
            counts["total_tokens"] = counts["input_tokens"] + counts["output_tokens"]
        model = (
            response.get("model_name")
            or response.get("model_id")
            or response.get("model")
        )
        input_details = usage.get("input_token_details") or {}
        cached = input_details.get(
            "cache_read",
            (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0),
        )
        cached = (
            cached
            if isinstance(cached, int) and not isinstance(cached, bool) and cached >= 0
            else 0
        )
        calls.append(
            {
                "message_id": field("id"),
                "model": model,
                "cached_input_tokens": cached,
                **counts,
            }
        )
    result = {
        "model_calls": len(calls),
        "calls_with_usage": sum(c["total_tokens"] is not None for c in calls),
        "complete": bool(calls) and all(c["total_tokens"] is not None for c in calls),
        "calls": calls,
    }
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        values = [c[name] for c in calls if c[name] is not None]
        result[name] = sum(values) if values else None
    return result


def load_pricing(
    path: Path | None, input_rate: float | None, output_rate: float | None
) -> dict[str, Any]:
    """Rates are currency units per million tokens, keyed by provider model id."""
    prices = json.loads(path.read_text(encoding="utf-8")) if path else {}
    if not isinstance(prices, dict):
        raise ValueError("Pricing JSON must be an object keyed by model name.")
    if (input_rate is None) != (output_rate is None):
        raise ValueError(
            "Provide both --input-cost-per-million and --output-cost-per-million."
        )
    if input_rate is not None:
        prices["*"] = {
            "input_per_million": input_rate,
            "output_per_million": output_rate,
        }
    for model, rates in prices.items():
        if (
            not isinstance(rates, dict)
            or not {"input_per_million", "output_per_million"} <= rates.keys()
        ):
            raise ValueError(
                f"Pricing for {model!r} requires input_per_million and output_per_million."
            )
        for key, value in rates.items():
            if key not in {
                "input_per_million",
                "output_per_million",
                "cached_input_per_million",
            }:
                raise ValueError(f"Unknown pricing field: {key!r}")
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise ValueError(
                    f"Pricing for {model!r}: {key} must be a finite nonnegative number."
                )
    return prices


def price_tokens(
    tokens: dict[str, Any], prices: Mapping[str, Any], currency: str
) -> dict[str, Any]:
    values = []
    for call in tokens["calls"]:
        rates = prices.get(call["model"], prices.get("*"))
        cost = None
        if (
            rates is not None
            and call["input_tokens"] is not None
            and call["output_tokens"] is not None
        ):
            cached = min(call["cached_input_tokens"], call["input_tokens"])
            cost = (
                (call["input_tokens"] - cached) * rates["input_per_million"]
                + cached
                * rates.get("cached_input_per_million", rates["input_per_million"])
                + call["output_tokens"] * rates["output_per_million"]
            ) / 1_000_000
            values.append(cost)
        call["estimated_cost"] = cost
    complete = tokens["complete"] and len(values) == tokens["model_calls"]
    known_cost = sum(values) if values else None
    return {
        "currency": currency,
        "estimated_cost": known_cost if complete else None,
        "known_cost": known_cost,
        "complete": complete,
        "priced_model_calls": len(values),
        "model_calls": tokens["model_calls"],
    }


def summarize_cost(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    values = [r["cost"]["estimated_cost"] for r in records if r["cost"]["complete"]]
    known = [
        r["cost"]["known_cost"] for r in records if r["cost"]["known_cost"] is not None
    ]
    complete = bool(records) and len(values) == len(records)
    return {
        "currency": records[0]["cost"]["currency"] if records else None,
        "total_cost": sum(values) if complete else None,
        "known_cost": sum(known) if known else None,
        "mean_cost_per_execution": sum(values) / len(values) if values else None,
        "complete": complete,
        "executions_with_complete_cost": len(values),
        "priced_model_calls": sum(r["cost"]["priced_model_calls"] for r in records),
        "model_calls": sum(r["cost"]["model_calls"] for r in records),
    }


def summarize_tokens(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    result = {
        "model_calls": sum(r["tokens"]["model_calls"] for r in records),
        "calls_with_usage": sum(r["tokens"]["calls_with_usage"] for r in records),
        "executions_with_usage": sum(
            r["tokens"]["total_tokens"] is not None for r in records
        ),
        "executions_with_complete_usage": sum(r["tokens"]["complete"] for r in records),
    }
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        values = [r["tokens"][name] for r in records if r["tokens"][name] is not None]
        result[name] = sum(values) if values else None
        result[f"mean_{name}_per_execution"] = (
            sum(values) / len(values) if values else None
        )
    return result


def summarize(records: Sequence[dict[str, Any]], ks: Sequence[int]) -> dict[str, Any]:
    by_case = defaultdict(list)
    for record in records:
        by_case[record["case_id"]].append(record)
    passed = sum(record["passed"] for record in records)
    errors = sum(record["status"] == "error" for record in records)
    evaluated = len(records) - errors
    estimates, eligible_counts = {}, {}
    for k in ks:
        values = [
            estimate_pass_at_k(len(samples), sum(s["passed"] for s in samples), k)
            for samples in by_case.values()
            if len(samples) >= k
        ]
        estimates[str(k)] = sum(values) / len(values) if values else None
        eligible_counts[str(k)] = len(values)
    metrics = {}
    for name in METRIC_NAMES:
        values = [r["metrics"][name] for r in records if r["status"] != "error"]
        metrics[name] = {
            "mean_score": sum(v["score"] for v in values) / len(values)
            if values
            else None,
            "pass_rate": sum(v["passed"] for v in values) / len(values)
            if values
            else None,
            "evaluated": len(values),
        }
    return {
        "tasks": len(by_case),
        "executions": len(records),
        "evaluated": evaluated,
        "passed": passed,
        "failed": evaluated - passed,
        "errors": errors,
        "pass_rate": passed / len(records) if records else None,
        "error_rate": errors / len(records) if records else None,
        "mean_duration_seconds": (
            sum(r["duration_seconds"] for r in records) / len(records)
            if records
            else None
        ),
        "pass_at_k": estimates,
        "pass_at_k_tasks": eligible_counts,
        "metrics": metrics,
        "tokens": summarize_tokens(records),
        "cost": summarize_cost(records),
    }


class _RecordedAgent:
    """Keep the returned state even when a judge subsequently raises."""

    def __init__(self, agent: BaseAgent):
        self.agent = agent
        self.state = None
        self.input = None
        self.thread_id = None
        self.recorder = _ModelCallRecorder()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.agent, name)

    def get_tools(self) -> list[Any]:
        tools = list(self.agent.get_tools())
        get_subagents = getattr(self.agent, "get_subagents", None)
        if callable(get_subagents):
            for subagent in get_subagents().values():
                get_tools = getattr(subagent, "get_tools", None)
                if callable(get_tools):
                    tools.extend(get_tools())
        return tools

    def extract_text(self, state: Any) -> str:
        # Evidence may include nested calls, but the answer comes from the
        # original agent state and its own extraction implementation.
        return self.agent.extract_text(self.state)

    def invoke(self, input: Any, **kwargs: Any) -> Any:
        self.input = input
        self.thread_id = kwargs.get("thread_id")
        token = _usage_callback.set(self.recorder)
        try:
            self.state = self.agent.invoke(input, **kwargs)
        finally:
            _usage_callback.reset(token)
        if isinstance(self.state, Mapping) and self.recorder.events:
            initial = [
                message
                for message in AgentEvaluator._execution_messages(self.state)
                if message.get("type", message.get("role"))
                in ("human", "user", "system")
            ]
            # The evaluator now sees actual nested model/tool events even when
            # orchestration reduces their results to strings in its own state.
            return {**self.state, "messages": initial + self.recorder.events}
        return self.state


def validate_judge_setup(judge_model: Any) -> None:
    """Initialize the judge before starting a run, without generating answers."""
    try:
        AgentEvaluator(BaseAgent(), judge_model=judge_model)
    except ModuleNotFoundError as exc:
        raise ValueError(
            f"Cannot initialize evaluation judge: missing dependency {exc.name!r}. "
            "Install it in the active environment with: "
            "python -m pip install -r requirements-eval.txt"
        ) from exc
    except Exception as exc:
        raise ValueError(
            f"Cannot initialize evaluation judge {judge_model!r}: {exc}"
        ) from exc


def execute_sample(
    cls: type[BaseAgent],
    case: dict[str, Any],
    attempt: int,
    *,
    run_id: str,
    agent_name: str,
    judge_model: Any,
    model: str | None,
    thresholds: dict[str, float],
    prices: Mapping[str, Any],
    currency: str,
) -> dict[str, Any]:
    started = time.perf_counter()
    record = {
        "run_id": run_id,
        "agent": agent_name,
        "agent_class": f"{cls.__module__}.{cls.__name__}",
        **case,
        "attempt": attempt,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "passed": False,
        "status": "error",
        "metrics": {},
        "actual_result": None,
        "execution": {},
        "error": None,
    }
    agent = None
    try:
        # A new instance and evaluator per sample prevent conversation/store
        # leakage from earlier samples. Module-level tool state is not reset.
        agent = _RecordedAgent(cls(**({"model": model} if model else {})))
        evaluator = AgentEvaluator(agent, judge_model=judge_model)
        try:
            result = evaluator.evaluate(case["entry"], **thresholds)
        except EvaluationFailedError as exc:
            result = exc.results[0]
        record.update(
            passed=result.passed,
            status="passed" if result.passed else "failed",
            actual_result=result.actual_result,
            execution=result.execution,
            metrics={
                name: {
                    "score": metric.score,
                    "threshold": metric.threshold,
                    "reason": metric.reason,
                    "passed": metric.passed,
                }
                for name, metric in result.metrics.items()
            },
        )
    except Exception as exc:
        record["error"] = {
            "type": type(exc).__name__,
            "message": str(exc),
            "traceback": traceback.format_exc(),
        }
        if agent is not None and isinstance(agent.state, Mapping):
            record["execution"]["messages"] = AgentEvaluator._execution_messages(
                agent.state
            )
            try:
                record["actual_result"] = agent.extract_text(agent.state)
            except Exception as extraction_error:
                # Preserve the original failure as the main error.
                record["extraction_error"] = str(extraction_error)
    finally:
        if agent is not None:
            record["agent_input"] = agent.input
            record["thread_id"] = agent.thread_id
            if record["status"] == "error" and agent.recorder.events:
                record["execution"]["messages"] = AgentEvaluator._execution_messages(
                    {"messages": agent.recorder.events}
                )
        captured = agent.recorder.messages if agent is not None else []
        state = (
            {"messages": captured}
            if captured
            else agent.state
            if agent is not None
            else None
        )
        record["tokens"] = collect_token_usage(state)
        record["tokens"]["source"] = "model_callbacks" if captured else "returned_state"
        record["cost"] = price_tokens(record["tokens"], prices, currency)
        record["model_calls"] = captured
        record["duration_seconds"] = time.perf_counter() - started
    return record


def _run_samples(
    agents: Mapping[str, type[BaseAgent]],
    cases: Sequence[dict[str, Any]],
    *,
    samples: int,
    concurrency: int,
    on_result: Callable[[dict[str, Any]], None],
    **options: Any,
) -> bool:
    """Run at most N samples at once; emit results only from the calling thread.

    Return True when interrupted. Parallel runs stop submitting work and drain
    started samples so their execution evidence, token usage and cost are saved.
    """
    jobs = (
        (name, cls, case, attempt)
        for name, cls in agents.items()
        for case in cases
        for attempt in range(1, samples + 1)
    )

    def execute(
        job: tuple[str, type[BaseAgent], dict[str, Any], int],
    ) -> dict[str, Any]:
        name, cls, case, attempt = job
        return execute_sample(cls, case, attempt, agent_name=name, **options)

    if concurrency == 1:
        for job in jobs:
            on_result(execute(job))
        return False

    # Keep only N outstanding futures, rather than queueing the whole run.
    # Cancellation can then prevent every sample that has not already started.
    with ThreadPoolExecutor(
        max_workers=concurrency, thread_name_prefix="benchmark"
    ) as pool:
        pending = set()

        def fill_workers() -> None:
            while len(pending) < concurrency:
                job = next(jobs, None)
                if job is None:
                    break
                pending.add(pool.submit(execute, job))

        try:
            fill_workers()
            while pending:
                done, _ = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
                for future in done:
                    pending.remove(future)
                    on_result(future.result())
                fill_workers()
        except KeyboardInterrupt:
            print(
                "Interrupted; stopping new samples and waiting for active samples to finish.",
                file=sys.stderr,
                flush=True,
            )
            for future in pending:
                future.cancel()
            for future in as_completed([f for f in pending if not f.cancelled()]):
                on_result(future.result())
            return True
    return False


def _pyplot() -> Any:
    # Matplotlib reads these variables during import.
    os.environ.setdefault("MPLCONFIGDIR", str(WORKSPACE / ".matplotlib"))
    os.environ.setdefault("XDG_CACHE_HOME", str(WORKSPACE / ".matplotlib" / "cache"))
    try:
        import matplotlib
    except ImportError as exc:
        raise ValueError(
            "Chart dependency missing. Install: python -m pip install -r requirements-eval.txt"
        ) from exc
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt


def write_chart(summary: dict[str, Any], path: Path, plt: Any) -> None:
    """Save a headless, shareable PNG with rate and score comparisons."""
    fig, axes = plt.subplots(4, 2, figsize=(16, 20), layout="constrained")
    agents = summary["agents"]
    difficulties = sorted(
        {d for a in agents.values() for d in a["by_difficulty"]},
        key=lambda d: ({"low": 0, "medium": 1, "high": 2}.get(d, 3), d),
    )
    datasets = sorted({d for a in agents.values() for d in a["by_dataset"]})
    ks = [str(k) for k in summary["config"]["pass_k"]]
    panels = [
        (axes[0, 0], difficulties, "Pass rate by difficulty", "by_difficulty"),
        (axes[0, 1], datasets, "Pass rate by dataset", "by_dataset"),
        (axes[1, 0], ks, "Overall pass@k", "pass_at_k"),
        (
            axes[1, 1],
            list(METRIC_NAMES),
            "Mean judge scores (evaluated samples)",
            "metrics",
        ),
        (
            axes[2, 0],
            difficulties,
            "Mean agent tokens per execution by difficulty",
            "tokens_by_difficulty",
        ),
        (
            axes[2, 1],
            ["input_tokens", "output_tokens", "total_tokens"],
            "Mean agent tokens per execution",
            "tokens",
        ),
        (
            axes[3, 0],
            ["all tasks"],
            f"Total estimated agent cost ({summary['config']['currency']})",
            "cost",
        ),
        (
            axes[3, 1],
            difficulties,
            f"Mean cost per execution by difficulty ({summary['config']['currency']})",
            "cost_by_difficulty",
        ),
    ]
    width = 0.8 / max(len(agents), 1)
    for ax, labels, title, group in panels:
        for index, (name, data) in enumerate(agents.items()):
            if group in ("by_difficulty", "by_dataset"):
                values = [
                    data[group].get(label, {}).get("pass_rate") for label in labels
                ]
            elif group == "pass_at_k":
                values = [data["overall"][group][label] for label in labels]
            elif group == "tokens_by_difficulty":
                values = [
                    data["by_difficulty"]
                    .get(label, {})
                    .get("tokens", {})
                    .get("mean_total_tokens_per_execution")
                    for label in labels
                ]
            elif group == "tokens":
                values = [
                    data["overall"]["tokens"][f"mean_{label}_per_execution"]
                    for label in labels
                ]
            elif group == "cost":
                values = [data["overall"]["cost"]["total_cost"]]
            elif group == "cost_by_difficulty":
                values = [
                    data["by_difficulty"]
                    .get(label, {})
                    .get("cost", {})
                    .get("mean_cost_per_execution")
                    for label in labels
                ]
            else:
                values = [
                    data["overall"]["metrics"][label]["mean_score"] for label in labels
                ]
            positions = [
                x - 0.4 + width / 2 + index * width for x in range(len(labels))
            ]
            bars = ax.bar(
                positions,
                [v if v is not None else float("nan") for v in values],
                width,
                label=name,
            )
            if len(labels) * len(agents) <= 30:
                ax.bar_label(
                    bars,
                    labels=[
                        "N/A"
                        if v is None
                        else (
                            f"{v:.1f}"
                            if group == "metrics"
                            else f"{v:,.0f}"
                            if group.startswith("tokens")
                            else f"{v:.4g}"
                            if group.startswith("cost")
                            else f"{v:.0%}"
                        )
                        for v in values
                    ],
                    fontsize=8,
                    padding=3,
                )
            for position, value in zip(positions, values):
                if value is None:
                    ax.text(
                        position,
                        0.02,
                        "N/A",
                        transform=ax.get_xaxis_transform(),
                        ha="center",
                        fontsize=8,
                    )
        ax.set_title(title)
        ax.set_xticks(range(len(labels)), [label.replace("_", " ") for label in labels])
        # All-NaN bars do not contribute data limits. Keep category coordinates
        # valid so N/A labels cannot expand the layout far beyond the axes.
        ax.set_xlim(-0.5, max(len(labels) - 0.5, 0.5))
        ax.tick_params(axis="x", labelrotation=20)
        ax.set_axisbelow(True)
        ax.grid(axis="y", alpha=0.25)
        if group == "metrics":
            ax.set_ylim(0, 10.8)
            ax.set_ylabel("Score (1–10)")
        elif group.startswith("tokens"):
            ax.set_ylabel("Tokens (reported usage)")
            ax.margins(y=0.15)
            ax.set_ylim(bottom=0)
        elif group.startswith("cost"):
            ax.set_ylabel(summary["config"]["currency"])
            ax.margins(y=0.15)
            ax.set_ylim(bottom=0)
        else:
            from matplotlib.ticker import PercentFormatter

            ax.set_ylim(0, 1.12)
            ax.yaxis.set_major_formatter(PercentFormatter(1))
            ax.set_ylabel("Pass rate")
        ax.legend(fontsize=8, loc="upper left")
    fig.suptitle(
        f"Agent benchmark — {summary['run_id']} ({summary['status']})\n"
        "Errors count as unsuccessful samples; tokens and cost exclude judging",
        fontsize=14,
    )
    fig.savefig(path, dpi=160)
    plt.close(fig)


def write_task_token_chart(summary: dict[str, Any], path: Path, plt: Any) -> None:
    agents = summary["agents"]
    case_ids = list(
        dict.fromkeys(
            case_id for data in agents.values() for case_id in data["by_task"]
        )
    )
    fig, ax = plt.subplots(
        figsize=(13, max(4, len(case_ids) * 0.4 + 2)), layout="constrained"
    )
    width = 0.8 / max(len(agents), 1)
    for index, (name, data) in enumerate(agents.items()):
        values = [
            data["by_task"]
            .get(case_id, {})
            .get("tokens", {})
            .get("mean_total_tokens_per_execution")
            for case_id in case_ids
        ]
        positions = [y - 0.4 + width / 2 + index * width for y in range(len(case_ids))]
        bars = ax.barh(
            positions,
            [v if v is not None else float("nan") for v in values],
            width,
            label=name,
        )
        ax.bar_label(
            bars,
            labels=[f"{v:,.0f}" if v is not None else "N/A" for v in values],
            padding=3,
            fontsize=7,
        )
        for position, value in zip(positions, values):
            if value is None:
                ax.text(
                    0.01,
                    position,
                    "N/A",
                    transform=ax.get_yaxis_transform(),
                    fontsize=7,
                )
    ax.set_yticks(range(len(case_ids)), case_ids, fontsize=8)
    ax.set_ylim(max(len(case_ids) - 0.5, 0.5), -0.5)
    ax.set_xlabel("Mean agent total tokens per execution (input + output)")
    ax.set_title(
        f"Agent token use by task — {summary['run_id']}\nReported usage only; excludes judge tokens. See JSON for coverage."
    )
    ax.set_axisbelow(True)
    ax.grid(axis="x", alpha=0.25)
    ax.margins(x=0.15)
    ax.legend()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _threshold(value: str) -> float:
    try:
        return AgentEvaluator._validate_threshold(float(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--agents",
        nargs="+",
        help="Agent names, class names or module names (e.g. default).",
    )
    parser.add_argument(
        "--list-agents", action="store_true", help="List available agents and exit."
    )
    parser.add_argument(
        "--datasets",
        nargs="+",
        help="Dataset names or JSONL paths; default: all datasets/*.jsonl.",
    )
    parser.add_argument(
        "--difficulties",
        "--complexities",
        nargs="+",
        help="Filter complexity labels (e.g. low medium).",
    )
    parser.add_argument(
        "--limit", type=_positive_int, help="Maximum selected cases per dataset."
    )
    parser.add_argument(
        "--samples",
        "--attempts",
        type=_positive_int,
        default=1,
        help="Independent samples per agent and case (default: 1).",
    )
    parser.add_argument(
        "--concurrency",
        type=_positive_int,
        default=1,
        help="Maximum simultaneous sample executions, including judging (default: 1).",
    )
    parser.add_argument(
        "--pass-k",
        nargs="+",
        type=_positive_int,
        default=[1],
        help="Values of k to estimate; each must be <= samples (default: 1).",
    )
    parser.add_argument(
        "--judge-model",
        default=os.getenv("EVAL_JUDGE_MODEL"),
        help="DeepEval model name; defaults to EVAL_JUDGE_MODEL.",
    )
    parser.add_argument(
        "--model",
        help="Pass model=... to each agent; routing agents may still select worker models. Otherwise use agent configuration / AGENT_MODEL.",
    )
    parser.add_argument(
        "--pricing",
        type=Path,
        help="JSON model pricing: {model: {input_per_million, output_per_million, cached_input_per_million?}}. '*' is a fallback.",
    )
    parser.add_argument(
        "--input-cost-per-million",
        type=float,
        help="Fallback input price per million tokens for all models.",
    )
    parser.add_argument(
        "--output-cost-per-million",
        type=float,
        help="Fallback output price per million tokens for all models.",
    )
    parser.add_argument(
        "--currency",
        default="USD",
        help="Currency label for supplied prices (default: USD).",
    )
    parser.add_argument(
        "--threshold",
        type=_threshold,
        default=7.0,
        help="Default passing score, 1–10 (default: 7).",
    )
    for name in METRIC_NAMES:
        parser.add_argument(
            f"--{name.replace('_', '-')}-threshold",
            type=_threshold,
            help=f"Override the {name} threshold.",
        )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=WORKSPACE / "metrics",
        help="Artifact parent directory (default: workspace/metrics).",
    )
    parser.add_argument(
        "--run-id",
        help="Run directory name; default: UTC timestamp plus a random suffix.",
    )
    parser.add_argument(
        "--fail-on-failure",
        action="store_true",
        help="Exit 1 if any sample fails a judge check (errors always exit 1).",
    )
    return parser


def run_benchmark(
    args: argparse.Namespace,
    agents: Mapping[str, type[BaseAgent]],
    cases: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    plt: Any,
    prices: Mapping[str, Any],
) -> dict[str, Any]:
    validate_judge_setup(args.judge_model)
    run_id = (
        args.run_id
        or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
    )
    output = args.output_dir.resolve() / run_id
    output.mkdir(parents=True, exist_ok=False)
    thresholds = {"threshold": args.threshold}
    thresholds.update(
        {
            f"{name}_threshold": getattr(args, f"{name}_threshold")
            for name in METRIC_NAMES
            if getattr(args, f"{name}_threshold") is not None
        }
    )
    summary = {
        "schema_version": 1,
        "run_id": run_id,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "config": {
            "agents": list(agents),
            "judge_model": args.judge_model,
            "model_override": args.model,
            "samples": args.samples,
            "concurrency": args.concurrency,
            "pass_k": sorted(set(args.pass_k)),
            "thresholds": {
                name: thresholds.get(f"{name}_threshold", args.threshold)
                for name in METRIC_NAMES
            },
            "datasets": sources,
            "difficulties": args.difficulties,
            "limit_per_dataset": args.limit,
            "planned_executions": len(agents) * len(cases) * args.samples,
            "pass_at_k_method": "mean over tasks of 1 - C(n-c,k)/C(n,k); errors count as unsuccessful samples",
            "metric_averages": "evaluated samples only; operational errors excluded",
            "token_usage": "agent model calls only, summed across each execution; judge tokens excluded; null means unavailable; partial totals flagged by coverage",
            "token_averages": "executions with reported usage only, including failures and errors with returned model state; inspect coverage before comparing agents",
            "pricing": dict(prices),
            "currency": args.currency,
            "cost_method": "agent tokens times supplied per-million rates; includes classifier/planner/subagents; excludes judge cost; unknown usage or rates makes total_cost null and known_cost partial",
        },
        "artifacts": {
            "traces": "traces.jsonl",
            "summary": "summary.json",
            "chart": "chart.png",
            "task_tokens_chart": "tokens_by_task.png",
        },
        "agents": {},
    }
    summary_path = output / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    records = []
    started = time.perf_counter()
    print(
        f"Run {run_id}: {summary['config']['planned_executions']} executions "
        f"(concurrency {args.concurrency}) → {output}",
        flush=True,
    )
    try:
        with (output / "traces.jsonl").open("x", encoding="utf-8") as traces:

            def save_record(record: dict[str, Any]) -> None:
                traces.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                traces.flush()
                records.append(record)
                detail = f": {record['error']['message']}" if record["error"] else ""
                print(
                    f"[{len(records)}/{summary['config']['planned_executions']}] "
                    f"{record['agent']} {record['case_id']} sample {record['attempt']}: "
                    f"{record['status']}{detail}",
                    flush=True,
                )

            interrupted = _run_samples(
                agents,
                cases,
                samples=args.samples,
                concurrency=args.concurrency,
                on_result=save_record,
                run_id=run_id,
                judge_model=args.judge_model,
                model=args.model,
                thresholds=thresholds,
                prices=prices,
                currency=args.currency,
            )
        if interrupted:
            summary["status"] = "interrupted"
        else:
            summary["status"] = (
                "completed_with_errors"
                if any(r["status"] == "error" for r in records)
                else "completed"
            )
    except KeyboardInterrupt:
        summary["status"] = "interrupted"
        print(
            "Interrupted; saving completed samples and partial summary.",
            file=sys.stderr,
        )
    finally:
        case_order = {case["case_id"]: index for index, case in enumerate(cases)}
        for name in agents:
            samples = [r for r in records if r["agent"] == name]
            samples.sort(key=lambda r: (case_order[r["case_id"]], r["attempt"]))
            data = {"overall": summarize(samples, summary["config"]["pass_k"])}
            for field, key in (
                ("difficulty", "by_difficulty"),
                ("dataset", "by_dataset"),
            ):
                groups = defaultdict(list)
                for record in samples:
                    groups[record[field]].append(record)
                data[key] = {
                    label: summarize(group, summary["config"]["pass_k"])
                    for label, group in sorted(groups.items())
                }
            task_groups = defaultdict(list)
            for record in samples:
                task_groups[record["case_id"]].append(record)
            data["by_task"] = {
                case_id: {
                    "task": group[0]["entry"]["task"],
                    "dataset": group[0]["dataset"],
                    "difficulty": group[0]["difficulty"],
                    **summarize(group, summary["config"]["pass_k"]),
                }
                for case_id, group in task_groups.items()
            }
            summary["agents"][name] = data
        summary["finished_at"] = datetime.now(timezone.utc).isoformat()
        summary["duration_seconds"] = time.perf_counter() - started
        summary_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        write_chart(summary, output / "chart.png", plt)
        write_task_token_chart(summary, output / "tokens_by_task.png", plt)
    print(f"Artifacts saved to {output}", flush=True)
    for name, data in summary["agents"].items():
        overall = data["overall"]
        rates = ", ".join(
            f"pass@{k}={v:.1%}" if v is not None else f"pass@{k}=N/A"
            for k, v in overall["pass_at_k"].items()
        )
        cost = overall["cost"]["total_cost"]
        cost_label = (
            f"{cost:.6f} {args.currency}"
            if cost is not None
            else "unavailable (see pricing/coverage)"
        )
        print(
            f"{name}: {overall['passed']}/{overall['executions']} passed, {overall['errors']} errors; {rates}; total cost={cost_label}"
        )
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        available = discover_agents()
        if args.list_agents:
            for name, cls in sorted(available.items()):
                print(f"{name}\t{cls.__name__}\t{cls.description}")
            return 0
        if not args.agents:
            parser.error("--agents is required (or use --list-agents)")
        agents = resolve_agents(args.agents, available)
        if not args.judge_model or not args.judge_model.strip():
            parser.error("--judge-model or EVAL_JUDGE_MODEL is required")
        if max(args.pass_k) > args.samples:
            parser.error("every --pass-k value must be <= --samples")
        if args.run_id and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.run_id):
            parser.error(
                "--run-id must begin with a letter/digit and contain only letters, digits, _, - or ."
            )
        cases, sources = load_cases(
            args.datasets, difficulties=args.difficulties, limit=args.limit
        )
        prices = load_pricing(
            args.pricing, args.input_cost_per_million, args.output_cost_per_million
        )
        if importlib.util.find_spec("deepeval") is None:
            parser.error(
                "Install the evaluator dependencies: python -m pip install -r requirements-eval.txt"
            )
        plt = _pyplot()
        summary = run_benchmark(args, agents, cases, sources, plt, prices)
    except (ValueError, OSError, ImportError) as exc:
        parser.error(str(exc))
    if summary["status"] == "interrupted":
        return 130
    if any(data["overall"]["errors"] for data in summary["agents"].values()):
        return 1
    if args.fail_on_failure and any(
        data["overall"]["failed"] for data in summary["agents"].values()
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
