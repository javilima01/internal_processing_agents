"""Dependency-aware orchestrator agent.

The orchestrator plans first, then executes each subtask on a focused subagent
only after that subtask's ``depends_on`` results are available. Execution is
sequential, so a dependent subtask never starts before its prerequisites finish.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, NotRequired, TypedDict

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, Field, ValidationError

from ._subagent import create_default_subagents
from .base import BaseAgent
from .prompts import TEMPLATES_DIR, load_prompt_template

logger = logging.getLogger(__name__)


class PlanStep(BaseModel):
    """One unit of work assigned to a subagent."""

    id: str = Field(description="Unique short id within this plan, for example 'hr-1'.")
    agent: str = Field(description="Subagent name from the available subagents list.")
    task: str = Field(
        description=(
            "Self-contained instruction for the subagent, including all names, "
            "ids, dates, amounts and constraints already supplied."
        )
    )
    depends_on: list[str] = Field(
        default_factory=list,
        description=(
            "Ids of subtasks whose results this step needs. The orchestrator "
            "waits for them before running this step."
        ),
    )


class Plan(BaseModel):
    """A small, dependency-aware plan produced by the main agent."""

    steps: list[PlanStep] = Field(
        default_factory=list,
        description=(
            "Ordered subtasks. Leave empty when no specialist work is needed."
        ),
    )


class OrchestrationError(RuntimeError):
    """Raised when the orchestrator cannot produce or execute a plan."""


class InvalidPlanError(OrchestrationError):
    """Raised when the planner returns an invalid or impossible plan."""


class OrchestratorState(TypedDict):
    """LangGraph state for one orchestrator turn."""

    messages: Annotated[list[AnyMessage], add_messages]
    plan: NotRequired[list[dict[str, Any]]]
    results: NotRequired[dict[str, str]]
    final_answer: NotRequired[str]


class OrchestratorAgent(BaseAgent):
    """Main agent that plans work and delegates it to focused subagents.

    The main model creates a structured :class:`Plan`, the orchestrator runs
    ready subtasks sequentially, passes prerequisite results to dependent
    subagents, and asks the main model to synthesize the final answer.

    Subagents use ``AGENT_SUBAGENT_MODEL`` when set, falling back to the main
    model. Point that variable at a smaller or cheaper model so the main agent
    remains the more capable planner/synthesizer.
    """

    name = "orchestrator"
    description = (
        "Main internal-support agent that plans multi-step requests, delegates "
        "subtasks to focused HR, IT or Procurement subagents, and combines the "
        "results."
    )
    tools = ()
    max_steps: int = 8
    planner_structured_output_method: str | None = "json_schema"
    subagent_model: str | BaseChatModel | None = None
    subagent_model_options: Mapping[str, Any] | None = None
    subagent_model_env_var: str = "AGENT_SUBAGENT_MODEL"

    def __init__(
        self,
        *,
        subagent_model: str | BaseChatModel | None = None,
        subagent_model_options: Mapping[str, Any] | None = None,
        templates_dir: Path | str | None = None,
        max_steps: int | None = None,
        subagents: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        cls = type(self)
        self.subagent_model = (
            cls.subagent_model if subagent_model is None else subagent_model
        )
        options = (
            cls.subagent_model_options
            if subagent_model_options is None
            else subagent_model_options
        )
        self.subagent_model_options = dict(options) if options is not None else None
        self.templates_dir = (
            Path(templates_dir) if templates_dir is not None else TEMPLATES_DIR
        )
        self.max_steps = cls.max_steps if max_steps is None else max_steps
        if isinstance(self.max_steps, bool) or self.max_steps < 1:
            raise ValueError("max_steps must be a positive integer.")

        self._custom_subagents = (
            {str(name).lower(): agent for name, agent in subagents.items()}
            if subagents is not None
            else None
        )
        self._subagents: dict[str, Any] | None = (
            dict(self._custom_subagents) if self._custom_subagents is not None else None
        )
        self._planner: Any | None = None

    # ------------------------------------------------------------------
    # Model / subagent setup
    # ------------------------------------------------------------------
    def get_subagent_model(self) -> str | BaseChatModel | None:
        """Return the model used by subagents.

        ``AGENT_SUBAGENT_MODEL`` takes precedence over the main model. This lets
        callers use a smaller model for simple worker tasks.
        """
        model = self.subagent_model
        if model is None:
            model = self._getenv_str(self.subagent_model_env_var)
        if model is None:
            return self.get_model()
        if isinstance(model, BaseChatModel):
            return model
        return init_chat_model(model, **self.get_subagent_model_options())

    def get_subagent_model_options(self) -> dict[str, Any]:
        """Return kwargs for creating the subagent model."""
        if self.subagent_model_options is not None:
            return dict(self.subagent_model_options)
        return self.get_model_options()

    def get_subagents(self) -> dict[str, Any]:
        """Return the configured subagents, creating the defaults lazily."""
        if self._subagents is None:
            model = self.get_subagent_model()
            if model is None:
                raise ValueError(
                    f"{type(self).__name__} has no subagent model configured. "
                    "Set the `model`/`subagent_model` attribute, pass a model, "
                    f"or set the `{self.model_env_var}` or "
                    f"`{self.subagent_model_env_var}` environment variable."
                )
            self._subagents = create_default_subagents(
                model=model,
                templates_dir=self.templates_dir,
            )
        return self._subagents

    def _require_model(self) -> BaseChatModel:
        model = self.get_model()
        if model is None:
            raise ValueError(
                f"{type(self).__name__} has no model configured. Set the `model` "
                "class attribute, pass `model=...` to the constructor, or set "
                f"the `{self.model_env_var}` environment variable."
            )
        if isinstance(model, str):
            return init_chat_model(model, **self.get_model_options())
        return model

    def get_planner(self) -> Any:
        """Return the structured-output planner runnable."""
        if self._planner is None:
            model = self._require_model()
            method = self.planner_structured_output_method
            if method:
                try:
                    self._planner = model.with_structured_output(
                        Plan,
                        method=method,
                    )
                except TypeError:
                    self._planner = model.with_structured_output(Plan)
            else:
                self._planner = model.with_structured_output(Plan)
        return self._planner

    # ------------------------------------------------------------------
    # Prompt composition
    # ------------------------------------------------------------------
    def get_system_prompt(self) -> str:
        """Return the planner prompt used by this orchestrator."""
        return self.get_planner_prompt()

    def get_planner_prompt(self) -> str:
        """Load the planner prompt and append the live subagent catalogue."""
        template = load_prompt_template(
            self.templates_dir / "orchestrator" / "planner.yaml"
        )
        return f"{template.prompt}\n\n{self._render_subagent_catalogue()}".strip()

    def get_synthesis_prompt(self) -> str:
        """Load the synthesis prompt."""
        return load_prompt_template(
            self.templates_dir / "orchestrator" / "synthesis.yaml"
        ).prompt

    def _render_subagent_catalogue(self) -> str:
        lines = [
            "## Available subagents",
            "",
            "Use one of these names exactly in each step's `agent` field.",
            "",
        ]
        for name, subagent in self.get_subagents().items():
            description = " ".join(
                str(getattr(subagent, "description", "") or "").split()
            )
            lines.append(f"### {name}")
            if description:
                lines.append(description)
            get_tools = getattr(subagent, "get_tools", None)
            if callable(get_tools):
                tool_names = [getattr(tool, "name", "") for tool in get_tools()]
                tool_names = [tool_name for tool_name in tool_names if tool_name]
                if tool_names:
                    lines.append("Tools: " + ", ".join(tool_names))
            lines.append("")
        return "\n".join(lines).strip()

    # ------------------------------------------------------------------
    # Planning
    # ------------------------------------------------------------------
    def create_plan(self, messages: Sequence[AnyMessage]) -> list[dict[str, Any]]:
        """Ask the main model for a plan and validate it."""
        planner = self.get_planner()
        try:
            result = planner.invoke(
                [SystemMessage(content=self.get_planner_prompt()), *messages]
            )
        except Exception as exc:
            raise OrchestrationError(
                f"Planner failed: {type(exc).__name__}: {exc}"
            ) from exc

        if isinstance(result, Plan):
            plan = result
        elif isinstance(result, Mapping):
            try:
                plan = Plan.model_validate(result)
            except ValidationError as exc:
                raise InvalidPlanError(
                    f"Planner returned invalid plan data: {exc}"
                ) from exc
        else:
            raise InvalidPlanError(
                f"Planner must return a Plan object, got {type(result).__name__}."
            )
        return self._validate_plan(plan)

    def _validate_plan(self, plan: Plan) -> list[dict[str, Any]]:
        if len(plan.steps) > self.max_steps:
            raise InvalidPlanError(
                f"Plan has {len(plan.steps)} steps; the maximum is {self.max_steps}."
            )

        subagents = self.get_subagents()
        steps: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_step in plan.steps:
            step_id = raw_step.id.strip()
            agent = raw_step.agent.strip().lower()
            task = raw_step.task.strip()

            if not step_id:
                raise InvalidPlanError("Every plan step needs a non-empty id.")
            if not task:
                raise InvalidPlanError(f"Plan step {step_id!r} has an empty task.")
            if step_id in seen:
                raise InvalidPlanError(f"Duplicate plan step id {step_id!r}.")
            if agent not in subagents:
                valid = ", ".join(sorted(subagents))
                raise InvalidPlanError(
                    f"Plan step {step_id!r} uses unknown subagent {agent!r}. "
                    f"Expected one of: {valid}."
                )

            depends_on = list(
                dict.fromkeys(
                    dependency.strip()
                    for dependency in raw_step.depends_on
                    if dependency.strip()
                )
            )
            if step_id in depends_on:
                raise InvalidPlanError(
                    f"Plan step {step_id!r} cannot depend on itself."
                )

            seen.add(step_id)
            steps.append(
                {
                    "id": step_id,
                    "agent": agent,
                    "task": task,
                    "depends_on": depends_on,
                }
            )

        step_ids = {step["id"] for step in steps}
        for step in steps:
            unknown = [
                dependency
                for dependency in step["depends_on"]
                if dependency not in step_ids
            ]
            if unknown:
                raise InvalidPlanError(
                    f"Plan step {step['id']!r} depends on unknown step(s): "
                    f"{', '.join(unknown)}."
                )

        self._assert_acyclic(steps)
        return steps

    @staticmethod
    def _assert_acyclic(steps: Sequence[Mapping[str, Any]]) -> None:
        by_id = {str(step["id"]): step for step in steps}
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(step_id: str) -> None:
            if step_id in visited:
                return
            if step_id in visiting:
                raise InvalidPlanError(
                    f"Plan contains a dependency cycle involving {step_id!r}."
                )
            visiting.add(step_id)
            for dependency in by_id[step_id]["depends_on"]:
                visit(str(dependency))
            visiting.remove(step_id)
            visited.add(step_id)

        for step_id in by_id:
            visit(step_id)

    # ------------------------------------------------------------------
    # Graph nodes
    # ------------------------------------------------------------------
    def _plan_node(self, state: OrchestratorState) -> dict[str, Any]:
        messages = list(state.get("messages") or [])
        plan = self.create_plan(messages)
        return {"plan": plan, "results": {}, "final_answer": ""}

    def _execute_node(self, state: OrchestratorState) -> dict[str, Any]:
        plan = list(state.get("plan") or [])
        results: dict[str, str] = {}
        completed: set[str] = set()
        pending = list(plan)

        while pending:
            ready = next(
                (
                    step
                    for step in pending
                    if all(
                        dependency in completed
                        for dependency in step.get("depends_on", [])
                    )
                ),
                None,
            )
            if ready is None:
                raise InvalidPlanError(
                    "Plan contains a dependency cycle or a missing dependency."
                )
            step_id = str(ready["id"])
            results[step_id] = self.run_subtask(ready, state, results)
            completed.add(step_id)
            pending.remove(ready)

        return {"results": results}

    def _synthesize_node(self, state: OrchestratorState) -> dict[str, Any]:
        answer = self.create_answer(state)
        return {"messages": [AIMessage(content=answer)], "final_answer": answer}

    # ------------------------------------------------------------------
    # Subtask execution and synthesis
    # ------------------------------------------------------------------
    def run_subtask(
        self,
        step: Mapping[str, Any],
        state: OrchestratorState,
        results: Mapping[str, str],
    ) -> str:
        """Run one subtask on its assigned subagent."""
        agent_name = str(step["agent"])
        subagent = self.get_subagents().get(agent_name)
        if subagent is None:
            raise InvalidPlanError(f"No subagent registered for {agent_name!r}.")

        context = self._render_subtask(step, state, results)
        chat = getattr(subagent, "chat", None)
        if not callable(chat):
            raise OrchestrationError(f"Subagent {agent_name!r} does not expose chat().")

        try:
            output = chat(context)
        except Exception as exc:
            logger.exception("Subagent %r failed", agent_name)
            return f"SUBTASK FAILED ({agent_name}): {type(exc).__name__}: {exc}"

        if not isinstance(output, str):
            output = str(output)
        return output.strip() or "(the subagent returned no content)"

    def _render_subtask(
        self,
        step: Mapping[str, Any],
        state: OrchestratorState,
        results: Mapping[str, str],
    ) -> str:
        plan = {str(item["id"]): item for item in (state.get("plan") or [])}
        request = self._last_human_text(list(state.get("messages") or []))
        lines = [
            "Main request:",
            request or "(no user message)",
            "",
            "Your subtask:",
            str(step["task"]),
            "",
            "Prerequisite results:",
        ]

        dependencies = list(step.get("depends_on") or [])
        if not dependencies:
            lines.append("None.")
        else:
            for dependency in dependencies:
                dependency_id = str(dependency)
                dependency_step = plan.get(dependency_id, {})
                label = str(dependency_step.get("task", "")).strip()
                lines.append(f"- [{dependency_id}]" + (f" {label}" if label else ""))
                lines.append(
                    results.get(dependency_id, "(missing prerequisite result)")
                )

        return "\n".join(lines).strip()

    def create_answer(self, state: OrchestratorState) -> str:
        """Ask the main model to synthesize the final answer."""
        model = self._require_model()
        try:
            response = model.invoke(
                [
                    SystemMessage(content=self.get_synthesis_prompt()),
                    HumanMessage(content=self._render_results(state)),
                ]
            )
        except Exception as exc:
            raise OrchestrationError(
                f"Synthesis failed: {type(exc).__name__}: {exc}"
            ) from exc

        content = getattr(response, "content", None)
        if content is None:
            raise OrchestrationError("Synthesis model returned no content.")
        answer = BaseAgent._content_to_text(content).strip()
        if not answer:
            raise OrchestrationError("Synthesis model returned an empty answer.")
        return answer

    @staticmethod
    def _render_results(state: OrchestratorState) -> str:
        request = OrchestratorAgent._last_human_text(list(state.get("messages") or []))
        plan = list(state.get("plan") or [])
        results = dict(state.get("results") or {})
        lines = [
            "Original request:",
            request or "(no user message)",
            "",
            "Subtask results:",
        ]
        if not plan:
            lines.append("No specialist subtasks were required.")
        else:
            for step in plan:
                step_id = str(step["id"])
                lines.append(f"- [{step_id}] {step['agent']}: {step['task']}")
                lines.append(results.get(step_id, "(missing result)"))
        return "\n".join(lines).strip()

    @staticmethod
    def _last_human_text(messages: Sequence[AnyMessage]) -> str:
        for message in reversed(messages):
            if isinstance(message, HumanMessage):
                return message.text.strip()
        for message in reversed(messages):
            text = getattr(message, "text", "")
            if isinstance(text, str) and text.strip():
                return text.strip()
        return ""

    # ------------------------------------------------------------------
    # Graph lifecycle
    # ------------------------------------------------------------------
    def build(self, *, force: bool = False) -> CompiledStateGraph:
        """Compile the plan -> execute -> synthesize graph."""
        if self._graph is not None and not force:
            return self._graph
        if self.get_model() is None:
            raise ValueError(
                f"{type(self).__name__} has no model configured. Set the `model` "
                "class attribute, pass `model=...` to the constructor, or set "
                f"the `{self.model_env_var}` environment variable."
            )

        graph = StateGraph(OrchestratorState)
        graph.add_node("plan", self._plan_node)
        graph.add_node("execute", self._execute_node)
        graph.add_node("synthesize", self._synthesize_node)
        graph.add_edge(START, "plan")
        graph.add_edge("plan", "execute")
        graph.add_edge("execute", "synthesize")
        graph.add_edge("synthesize", END)

        self._graph = graph.compile(
            checkpointer=self.checkpointer,
            store=self.store,
            cache=self.cache,
            interrupt_before=(
                list(self.interrupt_before) if self.interrupt_before else None
            ),
            interrupt_after=(
                list(self.interrupt_after) if self.interrupt_after else None
            ),
            debug=self.debug,
            name=self.name,
        )
        return self._graph

    def rebuild(self) -> CompiledStateGraph:
        """Reset cached planner/subagents and rebuild the graph."""
        self._planner = None
        if self._custom_subagents is None:
            self._subagents = None
        self._graph = None
        return self.build()


__all__ = [
    "InvalidPlanError",
    "OrchestrationError",
    "OrchestratorAgent",
    "OrchestratorState",
    "Plan",
    "PlanStep",
]
