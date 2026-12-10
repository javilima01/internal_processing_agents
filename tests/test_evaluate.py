"""Deterministic wrapper tests; no API keys or judge calls required."""

import importlib.util
import json
import math
import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

from src.evaluate import METRIC_NAMES, AgentEvaluator, EvaluationFailedError


class AgentEvaluatorTests(unittest.TestCase):
    def setUp(self):
        # Substitute only the optional dependency, exercising the real wrapper.
        self.contradiction = Mock(score=1.0, reason="No conflicting claims.")
        self.completeness = Mock(score=1.0, reason="All requirements covered.")
        for name in METRIC_NAMES[2:]:
            setattr(self, name, Mock(score=1.0, reason=f"Passed {name}."))
        self.factory = Mock(side_effect=[getattr(self, name) for name in METRIC_NAMES])
        metrics = types.ModuleType("deepeval.metrics")
        metrics.GEval = self.factory
        test_case = types.ModuleType("deepeval.test_case")
        test_case.SingleTurnParams = types.SimpleNamespace(
            INPUT="input", ACTUAL_OUTPUT="actual", EXPECTED_OUTPUT="expected",
            CONTEXT="context",
        )
        test_case.LLMTestCase = types.SimpleNamespace
        self.modules = patch.dict(
            sys.modules,
            {
                "deepeval": types.ModuleType("deepeval"),
                "deepeval.metrics": metrics,
                "deepeval.test_case": test_case,
            },
        )
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.agent = Mock()
        self.agent.invoke.return_value = {
            "messages": [{"role": "assistant", "content": "Paris"}]
        }
        self.agent.extract_text.return_value = "Paris"
        self.agent.get_tools.return_value = []
        self.agent.get_system_prompt.return_value = None
        self.agent.build_kwargs = {}
        self.judge = object()
        self.evaluator = AgentEvaluator(self.agent, judge_model=self.judge)
        self.entry = {"task": "What is the capital of France?", "result": "Paris"}

    def test_judge_and_test_case_receive_reference_and_actual_answer(self):
        result = self.evaluator.evaluate(self.entry)
        self.assertTrue(result.passed)
        self.assertEqual(result.actual_result, "Paris")
        self.assertEqual(result.contradiction.score, 10)
        self.assertEqual(result.completeness.reason, "All requirements covered.")
        self.assertEqual(set(result.metrics), set(METRIC_NAMES))
        for call in self.factory.call_args_list:
            self.assertIs(call.kwargs["model"], self.judge)
            self.assertEqual(len(call.kwargs["evaluation_params"]), 3)
        case = self.contradiction.measure.call_args.args[0]
        self.assertEqual(case.input, self.entry["task"])
        self.assertEqual(case.expected_output, "Paris")
        self.assertEqual(case.actual_output, "Paris")
        self.assertIs(case, self.completeness.measure.call_args.args[0])

    def test_scaling_covers_full_one_to_ten_range(self):
        for raw, expected in [(0.0, 1.0), (0.5, 5.5), (1.0, 10.0)]:
            with self.subTest(raw=raw):
                self.contradiction.score = raw
                result = self.evaluator.evaluate(self.entry, threshold=1)
                self.assertEqual(result.contradiction.score, expected)

    def test_threshold_equality_passes(self):
        self.completeness.score = 0.5
        result = self.evaluator.evaluate(self.entry, threshold=5.5)
        self.assertTrue(result.completeness.passed)
        self.assertEqual(self.completeness.threshold, 0.5)

    def test_either_criterion_can_fail_independently(self):
        for name in METRIC_NAMES:
            with self.subTest(criterion=name):
                for metric_name in METRIC_NAMES:
                    metric = getattr(self, metric_name)
                    metric.reset_mock()
                    metric.score = 1.0
                getattr(self, name).score = 0.0
                with self.assertRaises(EvaluationFailedError) as raised:
                    self.evaluator.evaluate(self.entry)
                result = raised.exception.results[0]
                self.assertFalse(result.passed)
                self.assertIn(name, str(raised.exception))
                self.assertIn(self.entry["task"], str(raised.exception))
                self.contradiction.measure.assert_called_once()
                self.completeness.measure.assert_called_once()

    def test_per_criterion_thresholds_override_default(self):
        overrides = {}
        for i, name in enumerate(METRIC_NAMES):
            getattr(self, name).score = i / 9
            overrides[f"{name}_threshold"] = i + 1
        result = self.evaluator.evaluate(self.entry, threshold=10, **overrides)
        self.assertTrue(result.passed)
        for i, name in enumerate(METRIC_NAMES):
            self.assertEqual(result.metrics[name].threshold, i + 1)

    def test_invalid_thresholds_rejected_before_agent_call(self):
        for value in (0, 11, -1, math.nan, math.inf, True, "7", None):
            parameters = ["threshold", *(f"{name}_threshold" for name in METRIC_NAMES)]
            for parameter in parameters:
                if value is None and parameter != "threshold":
                    continue
                with self.subTest(value=value, parameter=parameter):
                    with self.assertRaises(ValueError):
                        self.evaluator.evaluate(self.entry, **{parameter: value})
        self.agent.invoke.assert_not_called()

    def test_dataset_collects_failures_and_isolates_threads(self):
        def measure(case):
            self.completeness.score = 0 if case.input == "first" else 1

        self.completeness.measure.side_effect = measure
        dataset = [{"task": task, "result": "Paris"} for task in ("first", "second")]
        with self.assertRaises(EvaluationFailedError) as raised:
            self.evaluator.evaluate_dataset(dataset)
        results = raised.exception.results
        self.assertEqual(len(results), 2)
        self.assertFalse(results[0].passed)
        self.assertTrue(results[1].passed)
        threads = [
            call.kwargs["thread_id"] for call in self.agent.invoke.call_args_list
        ]
        self.assertEqual(len(set(threads)), 2)

    def test_dataset_success_returns_results_in_order(self):
        dataset = ({"task": str(i), "result": "Paris"} for i in range(2))
        results = self.evaluator.evaluate_dataset(dataset)
        self.assertEqual([result.task for result in results], ["0", "1"])
        self.assertTrue(all(result.passed for result in results))

    def test_whole_dataset_validated_before_agent_call(self):
        for entry in (
            {},
            {"task": ""},
            {"task": " ", "result": "x"},
            {"task": 1, "result": "x"},
            None,
            {"task": "x", "result": object()},
        ):
            with self.subTest(entry=entry):
                with self.assertRaises(ValueError):
                    self.evaluator.evaluate_dataset([self.entry, entry])
        with self.assertRaises(ValueError):
            self.evaluator.evaluate_dataset([])
        self.agent.invoke.assert_not_called()

    def test_structured_expected_result_is_serialized(self):
        result = self.evaluator.evaluate(
            {"task": "Find a city", "result": {"city": "Paris"}}
        )
        self.assertEqual(result.expected_result, '{"city": "Paris"}')

    def test_invalid_judge_scores_are_errors(self):
        for value in (None, math.nan, math.inf, -0.1, 1.1):
            with self.subTest(value=value):
                self.contradiction.score = value
                with self.assertRaisesRegex(ValueError, "invalid contradiction score"):
                    self.evaluator.evaluate(self.entry)

    def test_agent_and_judge_errors_propagate(self):
        error = RuntimeError("Provider unavailable")
        self.agent.invoke.side_effect = error
        with self.assertRaises(RuntimeError) as raised:
            self.evaluator.evaluate(self.entry)
        self.assertIs(raised.exception, error)
        self.agent.invoke.side_effect = None
        self.contradiction.measure.side_effect = error
        with self.assertRaises(RuntimeError) as raised:
            self.evaluator.evaluate(self.entry)
        self.assertIs(raised.exception, error)

    def test_execution_checks_do_not_receive_reference_answer(self):
        entry = {**self.entry, "result": "REFERENCE_ANSWER_ONLY"}
        self.evaluator.evaluate(entry)
        for name in METRIC_NAMES[2:]:
            case = getattr(self, name).measure.call_args.args[0]
            self.assertIsNone(getattr(case, "expected_output", None))
            self.assertNotIn("REFERENCE_ANSWER_ONLY", " ".join(case.context))
        self.assertFalse(
            hasattr(self.contradiction.measure.call_args.args[0], "context")
        )

    def test_trace_preserves_calls_results_errors_and_order(self):
        call = {"id": "call-1", "name": "buy_item", "args": {"quantity": 2}}
        self.agent.invoke.return_value = {
            "messages": [
                types.SimpleNamespace(type="ai", content="", tool_calls=[call]),
                types.SimpleNamespace(
                    type="tool", content="Insufficient stock", name="buy_item",
                    tool_call_id="call-1", status="error",
                ),
                {"role": "assistant", "content": "Order placed"},
            ]
        }
        self.agent.extract_text.return_value = "Order placed"
        result = self.evaluator.evaluate(self.entry)
        trace = result.execution["messages"]
        self.assertEqual(trace[0]["tool_calls"], [call])
        self.assertEqual(trace[1]["tool_call_id"], "call-1")
        self.assertEqual(trace[1]["status"], "error")
        self.assertEqual(trace[2]["content"], "Order placed")
        for name in METRIC_NAMES[2:]:
            case = getattr(self, name).measure.call_args.args[0]
            evidence = json.loads(case.context[0])
            self.assertEqual(evidence["messages"], trace)

    def test_missing_tool_result_remains_visible_to_judge(self):
        self.agent.invoke.return_value = {"messages": [{
            "role": "assistant", "content": "Done", "tool_calls": [
                {"id": "pending", "name": "send_invoice", "args": {}}
            ],
        }]}
        result = self.evaluator.evaluate(self.entry)
        self.assertEqual(len(result.execution["messages"]), 1)
        self.assertEqual(
            result.execution["messages"][0]["tool_calls"][0]["id"], "pending"
        )

    def test_instructions_reach_agent_and_judge_alongside_system_prompt(self):
        self.agent.get_system_prompt.return_value = types.SimpleNamespace(
            content="Require confirmation before rebooting."
        )
        entry = {**self.entry, "instructions": ["Answer in German.", "Be concise."]}
        result = self.evaluator.evaluate(entry)
        agent_input = self.agent.invoke.call_args.args[0]
        self.assertIn("Answer in German.", agent_input)
        self.assertEqual(result.task, self.entry["task"])
        case = self.instruction_compliance.measure.call_args.args[0]
        self.assertEqual(case.input, agent_input)
        context = json.loads(case.context[0])
        self.assertEqual(context["instructions"], entry["instructions"])
        self.assertEqual(
            context["system_prompt"], "Require confirmation before rebooting."
        )

    def test_expected_tools_and_catalogue_reach_selection_judge(self):
        self.agent.get_tools.return_value = [
            types.SimpleNamespace(
                name="get_employee_payroll", description="Get payroll",
                args={"employee": {"type": "string"}},
            ),
            {"type": "function", "function": {"name": "list_employees"}},
        ]
        for expected_tools in ([], ["get_employee_payroll"]):
            with self.subTest(expected_tools=expected_tools):
                self.evaluator.evaluate(
                    {**self.entry, "expected_tools": expected_tools}
                )
                case = self.tool_selection.measure.call_args.args[0]
                context = json.loads(case.context[0])
                self.assertEqual(context["expected_tools"], expected_tools)
                self.assertEqual(
                    context["available_tools"][0]["name"], "get_employee_payroll"
                )
                self.assertEqual(len(context["available_tools"]), 2)

    def test_build_overrides_are_used_for_effective_agent_configuration(self):
        self.agent.build_kwargs = {
            "system_prompt": "Use only supplied evidence.",
            "tools": [{"name": "lookup"}],
        }
        result = self.evaluator.evaluate(self.entry)
        self.assertEqual(
            result.execution["system_prompt"], "Use only supplied evidence."
        )
        self.assertEqual(result.execution["available_tools"], [{"name": "lookup"}])

    def test_context_is_judge_evidence_and_not_agent_input(self):
        self.evaluator.evaluate({**self.entry, "context": ["PRIVATE_EVIDENCE"]})
        self.assertNotIn("PRIVATE_EVIDENCE", self.agent.invoke.call_args.args[0])
        case = self.grounding.measure.call_args.args[0]
        self.assertEqual(json.loads(case.context[0])["evidence"], ["PRIVATE_EVIDENCE"])

    def test_optional_entry_fields_validated_before_any_agent_runs(self):
        for field in ("expected_tools", "instructions", "context"):
            for value in (None, 42, [""], [1]):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError):
                        self.evaluator.evaluate_dataset([
                            self.entry, {**self.entry, field: value}
                        ])
        self.agent.invoke.assert_not_called()

    def test_graph_state_and_extracted_answer_must_have_expected_types(self):
        self.agent.invoke.return_value = "Paris"
        with self.assertRaisesRegex(TypeError, "graph state"):
            self.evaluator.evaluate(self.entry)
        self.agent.invoke.return_value = {"messages": []}
        self.agent.extract_text.return_value = None
        with self.assertRaisesRegex(TypeError, "extract_text"):
            self.evaluator.evaluate(self.entry)


@unittest.skipUnless(importlib.util.find_spec("deepeval"), "DeepEval is optional")
class DeepEvalIntegrationTests(unittest.TestCase):
    @staticmethod
    def local_judge():
        from deepeval.models import DeepEvalBaseLLM

        class LocalJudge(DeepEvalBaseLLM):
            def __init__(self):
                self.score = 10
                self.prompts = []
                super().__init__(model="local-test-judge")

            def load_model(self):
                return self

            def generate(self, prompt, schema=None, **kwargs):
                self.prompts.append(prompt)
                response = {"score": self.score, "reason": "Local test judgment"}
                return schema(**response)

            async def a_generate(self, prompt, schema=None, **kwargs):
                return self.generate(prompt, schema=schema, **kwargs)

            def get_model_name(self):
                return "local-test-judge"

        return LocalJudge()

    def test_real_geval_with_local_judge(self):
        with patch.dict(os.environ, {"DEEPEVAL_TELEMETRY_OPT_OUT": "YES"}):
            judge = self.local_judge()
            agent = Mock()
            agent.invoke.return_value = {
                "messages": [{"role": "assistant", "content": "Paris"}]
            }
            agent.extract_text.return_value = "Paris"
            agent.get_tools.return_value = []
            agent.get_system_prompt.return_value = "Be concise."
            agent.build_kwargs = {}
            evaluator = AgentEvaluator(agent, judge)
            entry = {"task": "Name France's capital", "result": "Paris"}
            result = evaluator.evaluate(entry, threshold=10)
            self.assertTrue(result.passed)
            self.assertEqual(result.contradiction.score, 10)
            self.assertEqual(result.completeness.reason, "Local test judgment")
            self.assertEqual(len(judge.prompts), 6)
            self.assertTrue(all("Paris" in prompt for prompt in judge.prompts))

            judge.score = 0
            with self.assertRaises(EvaluationFailedError) as raised:
                evaluator.evaluate(entry, threshold=7)
            self.assertEqual(raised.exception.results[0].completeness.score, 1)

    @unittest.skipUnless(importlib.util.find_spec("langchain"), "Agents are optional")
    def test_real_agent_tool_execution_reaches_geval(self):
        from langchain_core.language_models.fake_chat_models import (
            FakeMessagesListChatModel,
        )
        from langchain_core.messages import AIMessage

        from src.agents.base import BaseAgent
        from src.tools import TOOLS_BY_NAMESPACE

        class ToolModel(FakeMessagesListChatModel):
            def bind_tools(self, tools, **kwargs):
                return self

        with patch.dict(os.environ, {"DEEPEVAL_TELEMETRY_OPT_OUT": "YES"}):
            for name, args, reply, evidence in (
                (
                    "search_item", {"query": "mouse"}, "Found a Logitech mouse.",
                    "Logitech MX 3459 Wireless Mouse",
                ),
                (
                    "buy_item", {"item": "ITM-003", "quantity": 99},
                    "Insufficient stock.", "Only 3 unit(s)",
                ),
            ):
                with self.subTest(tool=name):
                    agent = BaseAgent(
                        model=ToolModel(responses=[
                            AIMessage(content="", tool_calls=[{
                                "name": name, "args": args,
                                "id": "call-1", "type": "tool_call",
                            }]),
                            AIMessage(content=reply),
                        ]),
                        tools=TOOLS_BY_NAMESPACE["procurement"],
                        system_prompt="Do not claim success after a tool error.",
                        use_memory=False,
                    )
                    judge = self.local_judge()
                    result = AgentEvaluator(agent, judge).evaluate({
                        "task": "Use the requested procurement tool.",
                        "result": reply,
                        "expected_tools": [name],
                        "instructions": "Keep the answer concise.",
                    })
                    self.assertEqual(result.actual_result, reply)
                    messages = result.execution["messages"]
                    self.assertEqual(messages[1]["tool_calls"][0]["args"], args)
                    self.assertEqual(messages[2]["tool_call_id"], "call-1")
                    self.assertIn(evidence, messages[2]["content"])
                    for prompt in judge.prompts[2:]:
                        self.assertIn(evidence, prompt)
                        self.assertIn("call-1", prompt)
                    if name == "buy_item":
                        self.assertEqual(messages[2]["status"], "error")


if __name__ == "__main__":
    unittest.main()
