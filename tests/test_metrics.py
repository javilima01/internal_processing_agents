"""Benchmark accounting and CLI integration, without provider requests."""

import contextlib
import io
import itertools
import json
import math
import sys
import tempfile
import threading
import types
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from src import metrics
from src.agents.base import BaseAgent


class _Judge:
    def __init__(self, **kwargs):
        self.score = 1.0
        self.reason = "Test judge"

    def measure(self, case):
        if case.actual_output == "judge-error":
            raise RuntimeError("judge unavailable")
        self.score = 0.0 if case.actual_output == "bad" else 1.0


class _ScriptedAgent(BaseAgent):
    name = "scripted"
    outcomes = itertools.repeat("good")
    scale = 1

    def invoke(self, input, **kwargs):
        outcome = next(type(self).outcomes)
        # A classifier/planner call whose response is discarded by the agent.
        hidden = AIMessage(
            content="classification",
            usage_metadata={
                "input_tokens": 10 * self.scale,
                "output_tokens": 2 * self.scale,
                "total_tokens": 12 * self.scale,
            },
            response_metadata={"model_name": "classifier"},
        )
        final = AIMessage(
            content=outcome,
            usage_metadata={
                "input_tokens": 30 * self.scale,
                "output_tokens": 5 * self.scale,
                "total_tokens": 35 * self.scale,
            },
            response_metadata={"model_name": "worker"},
        )
        llm = FakeMessagesListChatModel(responses=[hidden, final])
        llm.invoke("Classify")
        answer = llm.invoke(input)
        return {"messages": [HumanMessage(content=input), answer]}


class _OtherAgent(_ScriptedAgent):
    name = "other"
    scale = 2


class MetricsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Load plotting extensions before patch.dict(sys.modules); NumPy's
        # native extension cannot be unloaded and imported again in Python 3.14.
        metrics._pyplot()

    def setUp(self):
        modules = {
            "deepeval": types.ModuleType("deepeval"),
            "deepeval.metrics": types.ModuleType("deepeval.metrics"),
            "deepeval.test_case": types.ModuleType("deepeval.test_case"),
        }
        modules["deepeval.metrics"].GEval = _Judge
        modules["deepeval.test_case"].LLMTestCase = types.SimpleNamespace
        modules["deepeval.test_case"].SingleTurnParams = types.SimpleNamespace(
            INPUT="input",
            ACTUAL_OUTPUT="actual",
            EXPECTED_OUTPUT="expected",
            CONTEXT="context",
        )
        self.modules = patch.dict(sys.modules, modules)
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.case = {
            "case_id": "hr.jsonl:1",
            "dataset": "hr.jsonl",
            "line": 1,
            "difficulty": "low",
            "entry": {"task": "Task", "result": "good"},
        }
        self.prices = {
            "classifier": {"input_per_million": 1, "output_per_million": 2},
            "worker": {"input_per_million": 3, "output_per_million": 4},
        }

    def sample(self, outcome="good"):
        _ScriptedAgent.outcomes = iter([outcome])
        return metrics.execute_sample(
            _ScriptedAgent,
            self.case,
            1,
            run_id="test",
            agent_name="scripted",
            judge_model="test",
            model=None,
            thresholds={"threshold": 7},
            prices=self.prices,
            currency="USD",
        )

    def test_pass_at_k_estimator(self):
        self.assertAlmostEqual(metrics.estimate_pass_at_k(5, 2, 1), 0.4)
        self.assertAlmostEqual(metrics.estimate_pass_at_k(5, 2, 2), 0.7)
        self.assertEqual(metrics.estimate_pass_at_k(5, 0, 5), 0)
        self.assertEqual(metrics.estimate_pass_at_k(5, 1, 5), 1)
        with self.assertRaises(ValueError):
            metrics.estimate_pass_at_k(1, 1, 2)

    def test_callbacks_include_hidden_calls_and_exclude_judge(self):
        result = self.sample()
        self.assertTrue(result["passed"])
        self.assertEqual(result["tokens"]["model_calls"], 2)
        self.assertEqual(result["tokens"]["input_tokens"], 40)
        self.assertEqual(result["tokens"]["output_tokens"], 7)
        self.assertEqual(result["tokens"]["total_tokens"], 47)
        self.assertEqual(result["tokens"]["source"], "model_callbacks")
        self.assertAlmostEqual(result["cost"]["estimated_cost"], 0.000124)
        self.assertEqual(len(result["model_calls"]), 2)
        # Context must be removed before the evaluator invokes its own model.
        self.assertIsNone(metrics._usage_callback.get())

    def test_judge_failure_preserves_answer_tokens_and_execution(self):
        result = self.sample("judge-error")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["actual_result"], "judge-error")
        self.assertEqual(result["tokens"]["total_tokens"], 47)
        self.assertEqual(result["error"]["type"], "RuntimeError")
        self.assertTrue(result["execution"]["messages"])

    def test_nested_tool_calls_reach_the_evaluators_execution_evidence(self):
        @tool
        def lookup() -> str:
            """Return a test lookup result."""
            return "found"

        class Worker(BaseAgent):
            tools = (lookup,)

            def invoke(self, input, **kwargs):
                model = FakeMessagesListChatModel(
                    responses=[
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "name": "lookup",
                                    "args": {},
                                    "id": "call-lookup",
                                    "type": "tool_call",
                                }
                            ],
                            usage_metadata={
                                "input_tokens": 10,
                                "output_tokens": 2,
                                "total_tokens": 12,
                            },
                        ),
                        AIMessage(
                            content="found",
                            usage_metadata={
                                "input_tokens": 10,
                                "output_tokens": 2,
                                "total_tokens": 12,
                            },
                        ),
                    ]
                )
                request = model.invoke(input)
                lookup.invoke(request.tool_calls[0])
                return {"messages": [model.invoke("Continue")]}

        class NestedAgent(BaseAgent):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.worker = Worker()

            def get_subagents(self):
                return {"worker": self.worker}

            def invoke(self, input, **kwargs):
                self.worker.chat(input)
                response = FakeMessagesListChatModel(
                    responses=[
                        AIMessage(
                            content="summary",
                            usage_metadata={
                                "input_tokens": 30,
                                "output_tokens": 5,
                                "total_tokens": 35,
                            },
                        )
                    ]
                ).invoke("Summarize")
                # Like the orchestrator, discard all nested execution metadata.
                return {
                    "messages": [
                        HumanMessage(content=input),
                        AIMessage(content=response.content),
                    ]
                }

        result = metrics.execute_sample(
            NestedAgent,
            self.case,
            1,
            run_id="test",
            agent_name="nested",
            judge_model="test",
            model=None,
            thresholds={"threshold": 7},
            prices={"*": {"input_per_million": 1, "output_per_million": 1}},
            currency="USD",
        )
        self.assertEqual(result["status"], "passed", result["error"])
        self.assertEqual(result["actual_result"], "summary")
        self.assertEqual(result["tokens"]["total_tokens"], 59)
        execution = result["execution"]
        self.assertEqual(execution["available_tools"][0]["name"], "lookup")
        tools = [m for m in execution["messages"] if m.get("type") == "tool"]
        self.assertEqual(tools[0]["tool_call_id"], "call-lookup")
        self.assertEqual(tools[0]["content"], "found")

    def test_low_scores_are_judged_failures_and_errors_count_in_pass_at_k(self):
        records = [self.sample(), self.sample("bad"), self.sample("judge-error")]
        summary = metrics.summarize(records, [1, 2, 3])
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["metrics"]["grounding"]["evaluated"], 2)
        self.assertAlmostEqual(summary["pass_rate"], 1 / 3)
        self.assertAlmostEqual(summary["pass_at_k"]["2"], 2 / 3)
        self.assertEqual(summary["pass_at_k"]["3"], 1)
        self.assertEqual(summary["tokens"]["total_tokens"], 141)
        self.assertAlmostEqual(summary["cost"]["total_cost"], 0.000372)

    def test_usage_fallback_missing_data_and_cached_input_cost(self):
        state = {
            "messages": [
                {
                    "role": "assistant",
                    "response_metadata": {
                        "model_name": "worker",
                        "token_usage": {
                            "prompt_tokens": 100,
                            "completion_tokens": 20,
                            "total_tokens": 120,
                            "prompt_tokens_details": {"cached_tokens": 50},
                        },
                    },
                },
                {"type": "tool", "content": "not a model call"},
            ]
        }
        tokens = metrics.collect_token_usage(state)
        self.assertEqual(tokens["total_tokens"], 120)
        self.assertEqual(tokens["calls"][0]["cached_input_tokens"], 50)
        prices = {
            "worker": {
                "input_per_million": 2,
                "output_per_million": 4,
                "cached_input_per_million": 1,
            }
        }
        self.assertAlmostEqual(
            metrics.price_tokens(tokens, prices, "EUR")["estimated_cost"], 0.00023
        )
        state["messages"].append({"role": "assistant", "content": "no usage"})
        tokens = metrics.collect_token_usage(state)
        cost = metrics.price_tokens(tokens, prices, "USD")
        self.assertFalse(tokens["complete"])
        self.assertIsNone(cost["estimated_cost"])
        self.assertIsNotNone(cost["known_cost"])
        unknown = metrics.collect_token_usage({"messages": [{"type": "ai"}]})
        self.assertIsNone(unknown["total_tokens"])
        self.assertIsNone(metrics.price_tokens(unknown, {}, "USD")["estimated_cost"])

    def test_normalized_usage_is_not_double_counted(self):
        tokens = metrics.collect_token_usage(
            {
                "messages": [
                    {
                        "type": "ai",
                        "usage_metadata": {
                            "input_tokens": 2,
                            "output_tokens": 3,
                            "total_tokens": 5,
                        },
                        "response_metadata": {
                            "token_usage": {
                                "prompt_tokens": 100,
                                "completion_tokens": 200,
                            }
                        },
                    }
                ]
            }
        )
        self.assertEqual(tokens["total_tokens"], 5)

    def test_loads_real_datasets_and_normalizes_expected_tools(self):
        cases, sources = metrics.load_cases(None)
        self.assertEqual(len(cases), 100)
        self.assertEqual(len(sources), 4)
        self.assertEqual(
            cases[0]["entry"]["expected_tools"], cases[0]["entry"]["tools"]
        )
        self.assertEqual(len({case["case_id"] for case in cases}), 100)
        cases, _ = metrics.load_cases(
            ["hr", "hr.jsonl"], difficulties=["medium"], limit=1
        )
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["difficulty"], "medium")

    def test_rejects_malformed_dataset_with_line_number(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.jsonl"
            path.write_text(
                '{"task":"valid","result":"ok"}\n{"task":"missing result"}\n'
            )
            with self.assertRaisesRegex(ValueError, r"bad.jsonl:2"):
                metrics.load_cases([str(path)])

    def test_rejects_invalid_pricing(self):
        for value in (math.inf, math.nan, -1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                metrics.load_pricing(None, value, 1)
        with self.assertRaises(ValueError):
            metrics.load_pricing(None, 1, None)

    def test_cli_writes_comparable_traces_summaries_and_real_charts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "cases.jsonl"
            dataset.write_text(
                "\n".join(
                    json.dumps(
                        {
                            "task": f"Task {i}",
                            "result": "good",
                            "complexity": difficulty,
                            "tools": [],
                        }
                    )
                    for i, difficulty in enumerate(["low", "medium"])
                )
                + "\n"
            )
            args = metrics.build_parser().parse_args(
                [
                    "--agents",
                    "scripted",
                    "other",
                    "--judge-model",
                    "test",
                    "--samples",
                    "3",
                    "--concurrency",
                    "3",
                    "--pass-k",
                    "1",
                    "2",
                    "3",
                    "--output-dir",
                    str(root),
                    "--run-id",
                    "benchmark",
                ]
            )
            _ScriptedAgent.outcomes = itertools.cycle(["good", "bad", "judge-error"])
            _OtherAgent.outcomes = itertools.repeat("good")
            cases, sources = metrics.load_cases([str(dataset)])
            with contextlib.redirect_stdout(io.StringIO()):
                summary = metrics.run_benchmark(
                    args,
                    {"scripted": _ScriptedAgent, "other": _OtherAgent},
                    cases,
                    sources,
                    metrics._pyplot(),
                    self.prices,
                )
            output = root / "benchmark"
            records = [
                json.loads(line)
                for line in (output / "traces.jsonl").read_text().splitlines()
            ]
            self.assertEqual(len(records), 12)
            self.assertEqual(len({r["thread_id"] for r in records}), 12)
            self.assertEqual(summary["status"], "completed_with_errors")
            self.assertEqual(summary["config"]["concurrency"], 3)
            saved = json.loads((output / "summary.json").read_text())
            a, b = [saved["agents"][name] for name in ("scripted", "other")]
            self.assertEqual(a["overall"]["tokens"]["total_tokens"], 282)
            self.assertEqual(b["overall"]["tokens"]["total_tokens"], 564)
            self.assertAlmostEqual(
                b["overall"]["cost"]["total_cost"],
                2 * a["overall"]["cost"]["total_cost"],
            )
            for case_id in a["by_task"]:
                self.assertEqual(
                    a["by_task"][case_id]["tokens"]["mean_total_tokens_per_execution"],
                    47,
                )
                self.assertEqual(
                    b["by_task"][case_id]["tokens"]["mean_total_tokens_per_execution"],
                    94,
                )
            self.assertEqual(set(a["by_difficulty"]), {"low", "medium"})
            for filename in ("chart.png", "tokens_by_task.png"):
                self.assertTrue((output / filename).read_bytes().startswith(b"\x89PNG"))
            with self.assertRaises(FileExistsError):
                metrics.run_benchmark(
                    args, {"scripted": _ScriptedAgent}, cases, sources, None, {}
                )

    def test_cli_rejects_invalid_k_and_run_path_before_executing(self):
        available = {"scripted": _ScriptedAgent}
        for extra in (
            ["--samples", "1", "--pass-k", "2"],
            ["--run-id", "../escape"],
            ["--concurrency", "0"],
            ["--concurrency", "-1"],
        ):
            with patch.object(metrics, "discover_agents", return_value=available):
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as exc,
                ):
                    metrics.main(
                        ["--agents", "scripted", "--judge-model", "test", *extra]
                    )
                self.assertEqual(exc.exception.code, 2)

    def test_parallel_samples_are_bounded_and_keep_token_recorders_isolated(self):
        barrier = threading.Barrier(3)
        lock = threading.Lock()
        active = 0
        peak = 0
        instances = []

        class ConcurrentAgent(BaseAgent):
            def invoke(self, input, **kwargs):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                    instances.append(self)
                try:
                    barrier.wait(timeout=5)
                    n = int(input)
                    responses = [
                        AIMessage(
                            content=f"classify {n}",
                            usage_metadata={
                                "input_tokens": n,
                                "output_tokens": 1,
                                "total_tokens": n + 1,
                            },
                            response_metadata={"model_name": "classifier"},
                        ),
                        AIMessage(
                            content=f"answer {n}",
                            usage_metadata={
                                "input_tokens": 2 * n,
                                "output_tokens": 2,
                                "total_tokens": 2 * n + 2,
                            },
                            response_metadata={"model_name": "worker"},
                        ),
                    ]
                    model = FakeMessagesListChatModel(responses=responses)
                    model.invoke("Classify")
                    final = model.invoke(input)
                    return {"messages": [HumanMessage(content=input), final]}
                finally:
                    with lock:
                        active -= 1

        cases = [
            {
                **self.case,
                "case_id": f"hr.jsonl:{n}",
                "entry": {"task": str(n), "result": f"answer {n}"},
            }
            for n in range(1, 4)
        ]
        records, writer_threads = [], []

        def save(record):
            records.append(record)
            writer_threads.append(threading.get_ident())

        interrupted = metrics._run_samples(
            {"first": ConcurrentAgent, "second": ConcurrentAgent},
            cases,
            samples=1,
            concurrency=3,
            on_result=save,
            run_id="parallel",
            judge_model="test",
            model=None,
            thresholds={"threshold": 7},
            prices=self.prices,
            currency="USD",
        )
        self.assertFalse(interrupted)
        self.assertEqual(peak, 3)
        self.assertEqual(len(records), 6)
        self.assertEqual(len({id(agent) for agent in instances}), 6)
        self.assertEqual(len({r["thread_id"] for r in records}), 6)
        self.assertEqual(set(writer_threads), {threading.get_ident()})
        for record in records:
            n = int(record["entry"]["task"])
            self.assertEqual(record["status"], "passed", record["error"])
            self.assertEqual(record["tokens"]["model_calls"], 2)
            self.assertEqual(record["tokens"]["total_tokens"], 3 * n + 3)
            self.assertAlmostEqual(
                record["cost"]["estimated_cost"], (7 * n + 10) / 1_000_000
            )
            self.assertEqual(record["actual_result"], f"answer {n}")
        self.assertIsNone(metrics._usage_callback.get())

    def test_parallel_interrupt_drains_active_samples_and_saves_partial_run(self):
        template = self.sample()
        barrier = threading.Barrier(3)
        release = threading.Event()
        started = []
        lock = threading.Lock()

        def execute(cls, case, attempt, **kwargs):
            with lock:
                started.append(case["case_id"])
            barrier.wait(timeout=5)
            if not release.wait(timeout=5):
                raise TimeoutError("Test did not release running samples")
            return {
                **template,
                **case,
                "attempt": attempt,
                "agent": kwargs["agent_name"],
            }

        def interrupt(*args, **kwargs):
            barrier.wait(timeout=5)
            release.set()
            raise KeyboardInterrupt

        cases = [{**self.case, "case_id": f"hr.jsonl:{n}"} for n in range(1, 5)]
        with tempfile.TemporaryDirectory() as directory:
            args = metrics.build_parser().parse_args(
                [
                    "--judge-model",
                    "test",
                    "--concurrency",
                    "2",
                    "--output-dir",
                    directory,
                    "--run-id",
                    "interrupted",
                ]
            )
            with (
                patch.object(metrics, "execute_sample", side_effect=execute),
                patch.object(metrics, "wait", side_effect=interrupt),
                patch.object(metrics, "write_chart"),
                patch.object(metrics, "write_task_token_chart"),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                summary = metrics.run_benchmark(
                    args,
                    {"scripted": _ScriptedAgent},
                    cases,
                    [],
                    None,
                    self.prices,
                )
            self.assertEqual(len(started), 2)
            self.assertEqual(summary["status"], "interrupted")
            self.assertEqual(summary["config"]["planned_executions"], 4)
            self.assertEqual(summary["agents"]["scripted"]["overall"]["executions"], 2)
            output = Path(directory) / "interrupted"
            traces = [
                json.loads(line)
                for line in (output / "traces.jsonl").read_text().splitlines()
            ]
            self.assertEqual(len(traces), 2)
            self.assertEqual({r["case_id"] for r in traces}, set(started))
            self.assertTrue(all(r["tokens"]["total_tokens"] == 47 for r in traces))
            self.assertEqual(
                json.loads((output / "summary.json").read_text())["status"],
                "interrupted",
            )

    def test_missing_judge_dependency_fails_once_before_run_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            args = metrics.build_parser().parse_args(
                [
                    "--judge-model",
                    "claude-opus-5-5",
                    "--output-dir",
                    directory,
                    "--run-id",
                    "must-not-start",
                    "--samples",
                    "5",
                ]
            )
            missing = ModuleNotFoundError("No module named 'litellm'", name="litellm")
            with (
                patch.object(
                    metrics, "AgentEvaluator", side_effect=missing
                ) as evaluator,
                patch.object(_ScriptedAgent, "invoke") as invoke,
                self.assertRaisesRegex(
                    ValueError, "missing dependency 'litellm'.*requirements-eval.txt"
                ),
            ):
                metrics.run_benchmark(
                    args,
                    {"scripted": _ScriptedAgent},
                    [self.case],
                    [],
                    None,
                    {},
                )
            evaluator.assert_called_once()
            invoke.assert_not_called()
            self.assertFalse((Path(directory) / "must-not-start").exists())

    def test_charts_handle_all_missing_tokens_and_costs_without_layout_warning(self):
        record = self.sample("judge-error")
        record["tokens"] = metrics.collect_token_usage(None)
        record["cost"] = metrics.price_tokens(record["tokens"], {}, "USD")
        stats = metrics.summarize([record], [1, 3])
        data = {
            "overall": stats,
            "by_difficulty": {"low": stats, "medium": stats},
            "by_dataset": {
                name: stats
                for name in (
                    "hr.jsonl",
                    "it.jsonl",
                    "procurement.jsonl",
                    "combined.jsonl",
                )
            },
            "by_task": {f"hr.jsonl:{i}": stats for i in range(1, 5)},
        }
        summary = {
            "run_id": "missing-usage",
            "status": "completed_with_errors",
            "config": {"pass_k": [1, 3], "currency": "USD"},
            "agents": {
                name: data for name in ("default", "topic", "orchestrator", "router")
            },
        }
        with tempfile.TemporaryDirectory() as directory, warnings.catch_warnings():
            warnings.filterwarnings("error", message="constrained_layout.*")
            plt = metrics._pyplot()
            metrics.write_chart(summary, Path(directory) / "chart.png", plt)
            metrics.write_task_token_chart(summary, Path(directory) / "tokens.png", plt)


if __name__ == "__main__":
    unittest.main()
