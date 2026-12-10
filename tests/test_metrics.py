"""Benchmark accounting and CLI integration, without provider requests."""

import contextlib
import io
import itertools
import json
import math
import sys
import tempfile
import types
import unittest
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
        for extra in (["--samples", "1", "--pass-k", "2"], ["--run-id", "../escape"]):
            with patch.object(metrics, "discover_agents", return_value=available):
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as exc,
                ):
                    metrics.main(
                        ["--agents", "scripted", "--judge-model", "test", *extra]
                    )
                self.assertEqual(exc.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
