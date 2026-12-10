"""DefaultAgent prompt/template tests; no model or API key required."""

import unittest

from src.agents.default import DefaultAgent
from src.agents.prompts import load_prompt_templates
from src.tools import ALL_TOOLS


class DefaultAgentTests(unittest.TestCase):
    def test_exposes_every_registered_tool(self):
        agent = DefaultAgent()
        self.assertEqual(
            [tool.name for tool in agent.tools],
            [tool.name for tool in ALL_TOOLS],
        )

    def test_prompt_combines_templates_in_order(self):
        prompt = DefaultAgent().get_system_prompt()
        markers = (
            "You are 5uai's",
            "## HR",
            "## IT",
            "## Procurement",
            "## Available tools",
        )
        positions = [prompt.index(marker) for marker in markers]
        self.assertEqual(positions, sorted(positions))

    def test_prompt_contains_dynamic_tool_descriptions(self):
        prompt = DefaultAgent().get_system_prompt()
        for tool in ALL_TOOLS:
            description = " ".join((tool.description or "").split())
            self.assertIn(f"`{tool.name}`", prompt)
            self.assertIn(description, prompt)

    def test_templates_are_loaded_from_disk(self):
        templates = load_prompt_templates()
        self.assertEqual(
            [template.name for template in templates],
            ["default", "hr", "it", "procurement"],
        )


if __name__ == "__main__":
    unittest.main()
