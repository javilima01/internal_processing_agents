"""RouterAgent complexity routing tests; no API calls required."""

import asyncio
import unittest

from langchain_core.language_models.fake_chat_models import (
    FakeMessagesListChatModel,
)
from langchain_core.messages import AIMessage

from src.agents import RouterAgent


class FakeToolModel(FakeMessagesListChatModel):
    """Fake chat model that accepts bound tools without calling a provider."""

    def bind_tools(self, tools, **kwargs):
        return self


class FakeClassifier:
    """Deterministic classifier that returns preconfigured responses."""

    def __init__(self, *responses):
        self.responses = iter(responses)

    def ask(self, prompt, *, system_prompt=None):
        return next(self.responses)


def make_models(reply="done"):
    return {
        complexity: FakeToolModel(
            responses=[AIMessage(content=f"{complexity}:{reply}")]
        )
        for complexity in ("low", "medium", "high")
    }


def make_agent(*classifier_responses, models=None):
    return RouterAgent(
        classifier=FakeClassifier(*classifier_responses),
        complexity_models=models or make_models(),
        use_memory=False,
    )


class RouterParsingTests(unittest.TestCase):
    def test_default_model_map(self):
        self.assertEqual(RouterAgent().complexity_models["low"], "claude-haiku-5-5")
        self.assertEqual(RouterAgent().complexity_models["medium"], "claude-sonnet-5-5")
        self.assertEqual(RouterAgent().complexity_models["high"], "claude-opus-5-5")

    def test_parses_plain_labels_case_insensitively(self):
        self.assertEqual(RouterAgent.parse_complexity("LOW"), "low")
        self.assertEqual(RouterAgent.parse_complexity("Medium"), "medium")

    def test_parses_json_responses(self):
        self.assertEqual(
            RouterAgent.parse_complexity('{"complexity": "high"}'),
            "high",
        )
        self.assertEqual(
            RouterAgent.parse_complexity('```json\n["medium"]\n```'),
            "medium",
        )

    def test_parses_labels_inside_prose(self):
        self.assertEqual(
            RouterAgent.parse_complexity("The task is high complexity."),
            "high",
        )
        self.assertEqual(
            RouterAgent.parse_complexity("This is a complex request."),
            "high",
        )

    def test_unknown_response_falls_back_to_medium(self):
        self.assertEqual(RouterAgent.parse_complexity(""), "medium")
        self.assertEqual(
            RouterAgent.parse_complexity("I cannot classify this."),
            "medium",
        )


class RouterAgentTests(unittest.TestCase):
    def test_first_run_uses_the_classified_model(self):
        models = make_models()
        agent = make_agent("low", models=models)

        result = agent.invoke("Look up my profile.")

        self.assertEqual(agent.active_complexity, "low")
        self.assertIs(agent.get_model(), models["low"])
        self.assertEqual(agent.extract_text(result), "low:done")
        self.assertIsNotNone(agent._graph)

    def test_graph_is_rebuilt_when_complexity_changes(self):
        agent = make_agent("low", "high")
        agent.invoke("Look up my profile.")
        first_graph = agent._graph

        agent.invoke("Plan and execute a multi-step request.")

        self.assertIsNot(first_graph, agent._graph)
        self.assertEqual(agent.active_complexity, "high")

    def test_graph_is_reused_for_the_same_complexity(self):
        agent = make_agent("medium", "medium")
        agent.invoke("Check my payroll and system health.")
        first_graph = agent._graph

        agent.invoke("Now send the invoice too.")

        self.assertIs(first_graph, agent._graph)

    def test_model_has_a_fallback_before_classification(self):
        agent = make_agent("high")
        model = FakeToolModel(responses=[AIMessage(content="done")])
        agent.model = model
        agent._base_model = model

        self.assertIs(agent.get_model(), model)

    def test_input_without_text_keeps_the_current_complexity(self):
        agent = make_agent("high")
        agent.prepare_task("Plan a multi-step request.")

        agent.prepare_task(None)

        self.assertEqual(agent.active_complexity, "high")

    def test_async_invocation_classifies_before_running(self):
        agent = make_agent("high")

        result = asyncio.run(agent.ainvoke("Plan a multi-step request."))

        self.assertEqual(agent.extract_text(result), "high:done")
        self.assertEqual(agent.active_complexity, "high")


if __name__ == "__main__":
    unittest.main()
