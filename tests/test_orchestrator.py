"""Orchestrator planning and dependency-order tests; no API keys required."""

import unittest

from langchain_core.language_models.fake_chat_models import FakeListChatModel

from src.agents._subagent import SubAgent
from src.agents.orchestrator import (
    InvalidPlanError,
    OrchestratorAgent,
    Plan,
    PlanStep,
)
from src.tools import TOOLS_BY_NAMESPACE


class FakeModel(FakeListChatModel):
    """Fake model that accepts bound tools without contacting a provider."""

    def bind_tools(self, tools, **kwargs):
        return self


class FakeSubagent:
    def __init__(self, name, response, log):
        self.name = name
        self.description = f"{name} specialist"
        self.response = response
        self.log = log

    def get_tools(self):
        return []

    def chat(self, message):
        self.log.append((self.name, message))
        return self.response


class ExecutionAgent(OrchestratorAgent):
    model = FakeModel(responses=["unused"])

    def __init__(self, *, subagents, plan, answer="Final answer", **kwargs):
        super().__init__(subagents=subagents, use_memory=False, **kwargs)
        self._plan = plan
        self._answer = answer

    def create_plan(self, messages):
        return self._plan

    def create_answer(self, state):
        self.answer_state = state
        return self._answer


class OrchestratorExecutionTests(unittest.TestCase):
    def test_dependent_subtask_waits_and_receives_dependency_result(self):
        log = []
        agent = ExecutionAgent(
            subagents={
                "hr": FakeSubagent("hr", "Employee is in Engineering.", log),
                "it": FakeSubagent("it", "Device is healthy.", log),
            },
            plan=[
                {
                    "id": "hr-1",
                    "agent": "hr",
                    "task": "Find the employee.",
                    "depends_on": [],
                },
                {
                    "id": "it-1",
                    "agent": "it",
                    "task": "Check the device.",
                    "depends_on": ["hr-1"],
                },
            ],
        )

        result = agent.invoke("Please check the employee's laptop.")

        self.assertEqual([name for name, _ in log], ["hr", "it"])
        self.assertIn("Employee is in Engineering.", log[1][1])
        self.assertEqual(result["results"]["hr-1"], "Employee is in Engineering.")
        self.assertEqual(result["results"]["it-1"], "Device is healthy.")
        self.assertEqual(result["final_answer"], "Final answer")
        self.assertEqual(result["messages"][-1].content, "Final answer")

    def test_empty_plan_goes_straight_to_synthesis(self):
        log = []
        agent = ExecutionAgent(subagents={}, plan=[], answer="Direct answer")

        result = agent.invoke("Just say hello.")

        self.assertEqual(log, [])
        self.assertEqual(result["results"], {})
        self.assertEqual(result["final_answer"], "Direct answer")

    def test_subagent_failure_is_reported_to_synthesis(self):
        class FailingSubagent(FakeSubagent):
            def chat(self, message):
                raise RuntimeError("subagent crashed")

        log = []
        agent = ExecutionAgent(
            subagents={"hr": FailingSubagent("hr", "", log)},
            plan=[{"id": "hr-1", "agent": "hr", "task": "Lookup", "depends_on": []}],
        )

        with self.assertLogs("src.agents.orchestrator", level="ERROR"):
            result = agent.invoke("Look up the employee.")

        self.assertIn("SUBTASK FAILED (hr)", result["results"]["hr-1"])
        self.assertIn("subagent crashed", result["results"]["hr-1"])
        self.assertEqual(result["final_answer"], "Final answer")


class PlanValidationTests(unittest.TestCase):
    def setUp(self):
        self.agent = OrchestratorAgent(
            model=FakeModel(responses=["unused"]),
            subagent_model=FakeModel(responses=["unused"]),
            use_memory=False,
        )

    def validate(self, *steps):
        return self.agent._validate_plan(Plan(steps=list(steps)))

    def test_valid_plan_is_normalized(self):
        steps = self.validate(
            PlanStep(
                id=" hr-1 ",
                agent=" HR ",
                task=" Find the employee. ",
                depends_on=[""],
            ),
            PlanStep(
                id="it-1",
                agent="IT",
                task="Check the device.",
                depends_on=["hr-1", "hr-1"],
            ),
        )
        self.assertEqual(
            steps,
            [
                {
                    "id": "hr-1",
                    "agent": "hr",
                    "task": "Find the employee.",
                    "depends_on": [],
                },
                {
                    "id": "it-1",
                    "agent": "it",
                    "task": "Check the device.",
                    "depends_on": ["hr-1"],
                },
            ],
        )

    def test_unknown_agent_is_rejected(self):
        with self.assertRaisesRegex(InvalidPlanError, "unknown subagent"):
            self.validate(PlanStep(id="x", agent="sales", task="Sell something."))

    def test_duplicate_ids_are_rejected(self):
        with self.assertRaisesRegex(InvalidPlanError, "Duplicate"):
            self.validate(
                PlanStep(id="x", agent="hr", task="First."),
                PlanStep(id="x", agent="it", task="Second."),
            )

    def test_unknown_dependency_is_rejected(self):
        with self.assertRaisesRegex(InvalidPlanError, "unknown step"):
            self.validate(
                PlanStep(id="x", agent="hr", task="First.", depends_on=["missing"])
            )

    def test_self_dependency_is_rejected(self):
        with self.assertRaisesRegex(InvalidPlanError, "cannot depend on itself"):
            self.validate(PlanStep(id="x", agent="hr", task="First.", depends_on=["x"]))

    def test_cycle_is_rejected(self):
        with self.assertRaisesRegex(InvalidPlanError, "cycle"):
            self.validate(
                PlanStep(id="one", agent="hr", task="One.", depends_on=["two"]),
                PlanStep(id="two", agent="it", task="Two.", depends_on=["one"]),
            )

    def test_max_steps_is_enforced(self):
        self.agent.max_steps = 1
        with self.assertRaisesRegex(InvalidPlanError, "maximum"):
            self.validate(
                PlanStep(id="one", agent="hr", task="One."),
                PlanStep(id="two", agent="it", task="Two."),
            )


class OrchestratorPromptTests(unittest.TestCase):
    def setUp(self):
        self.agent = OrchestratorAgent(
            model=FakeModel(responses=["unused"]),
            subagent_model=FakeModel(responses=["unused"]),
            use_memory=False,
        )

    def test_planner_prompt_lists_live_subagents_and_tools(self):
        prompt = self.agent.get_planner_prompt()
        for namespace in TOOLS_BY_NAMESPACE:
            self.assertIn(f"### {namespace}", prompt)
            for tool in TOOLS_BY_NAMESPACE[namespace]:
                self.assertIn(tool.name, prompt)

    def test_subagent_prompt_has_worker_and_domain_sections(self):
        subagent = SubAgent(
            namespace="hr",
            model=FakeModel(responses=["unused"]),
        )
        prompt = subagent.get_system_prompt()
        self.assertIn("focused worker subagent", prompt)
        self.assertIn("## HR", prompt)
        self.assertIn("get_employee_info", prompt)
        self.assertNotIn("get_system_version", prompt)
        self.assertIn("## Available tools", prompt)

    def test_custom_model_instances_are_used_for_subagents(self):
        model = FakeModel(responses=["unused"])
        agent = OrchestratorAgent(
            model=model,
            subagent_model=model,
            use_memory=False,
        )
        self.assertIs(agent.get_subagent_model(), model)
        for subagent in agent.get_subagents().values():
            self.assertIs(subagent.get_model(), model)


if __name__ == "__main__":
    unittest.main()
