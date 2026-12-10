"""TopicAgent classification and tool-filtering tests; no API calls required."""

import asyncio
import unittest

from langchain_core.language_models.fake_chat_models import (
    FakeMessagesListChatModel,
)
from langchain_core.messages import AIMessage

from src.agents import TopicAgent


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


def make_agent(*classifier_responses, replies=("done",)):
    return TopicAgent(
        classifier=FakeClassifier(*classifier_responses),
        model=FakeToolModel(responses=[AIMessage(content=reply) for reply in replies]),
        use_memory=False,
    )


class TopicParsingTests(unittest.TestCase):
    def test_parses_json_arrays(self):
        self.assertEqual(
            TopicAgent.parse_topics('["HR", "IT"]'),
            frozenset({"hr", "it"}),
        )

    def test_parses_compact_lists(self):
        self.assertEqual(
            TopicAgent.parse_topics("HR and procurement"),
            frozenset({"hr", "procurement"}),
        )

    def test_unknown_response_means_no_filter(self):
        self.assertEqual(TopicAgent.parse_topics("I cannot classify this."), frozenset())

    def test_pronoun_it_does_not_select_the_it_topic(self):
        self.assertEqual(
            TopicAgent.parse_topics("I think it is an HR request."),
            frozenset({"hr"}),
        )


class TopicAgentTests(unittest.TestCase):
    def test_first_run_uses_only_classified_tools(self):
        agent = make_agent('["HR", "IT"]')

        agent.invoke("Who manages Tom and what OS is on my PC?")

        self.assertEqual(agent.active_topics, frozenset({"hr", "it"}))
        self.assertEqual(
            {tool.namespace for tool in agent.get_tools()},
            {"hr", "it"},
        )
        self.assertIsNotNone(agent._graph)

    def test_graph_is_rebuilt_when_topics_change(self):
        agent = make_agent('["HR"]', '["procurement"]')
        agent.invoke("Who manages Tom?")
        first_graph = agent._graph

        agent.invoke("Buy a mouse")

        self.assertIsNot(first_graph, agent._graph)
        self.assertEqual(
            {tool.namespace for tool in agent.get_tools()},
            {"procurement"},
        )

    def test_graph_is_reused_for_the_same_topics(self):
        agent = make_agent('["HR"]', '["HR"]')
        agent.invoke("Who manages Tom?")
        first_graph = agent._graph

        agent.invoke("What is his email?")

        self.assertIs(first_graph, agent._graph)

    def test_prompt_catalogue_only_contains_selected_tools(self):
        agent = make_agent('["HR"]')
        agent.prepare_task("Who manages Tom?")

        prompt = agent.get_system_prompt()

        self.assertIn("### HR", prompt)
        self.assertNotIn("### IT", prompt)
        self.assertNotIn("### PROCUREMENT", prompt)

    def test_input_without_text_keeps_the_current_filter(self):
        agent = make_agent('["IT"]')
        agent.prepare_task("What OS is on my PC?")

        agent.prepare_task(None)

        self.assertEqual(agent.active_topics, frozenset({"it"}))

    def test_async_invocation_classifies_before_running(self):
        agent = make_agent('["procurement"]', replies=("done",))

        result = asyncio.run(agent.ainvoke("Buy a mouse"))

        self.assertEqual(agent.extract_text(result), "done")
        self.assertEqual(agent.active_topics, frozenset({"procurement"}))


if __name__ == "__main__":
    unittest.main()
