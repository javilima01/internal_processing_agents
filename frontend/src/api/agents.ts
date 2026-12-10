import type { AgentInfo } from "../types";

/**
 * Fallback catalog used while the backend is unreachable or hasn't answered
 * yet. The live list always comes from GET /agents, so new agent modules in
 * src/agents show up automatically.
 */
export const FALLBACK_AGENTS: AgentInfo[] = [
  {
    name: "default",
    description:
      "General internal-support agent that handles HR, IT and Procurement requests and selects tools dynamically.",
    source: "default.py",
  },
  {
    name: "orchestrator",
    description:
      "Plans multi-step requests, delegates subtasks to focused HR, IT or Procurement subagents, and combines the results.",
    source: "orchestrator.py",
  },
  {
    name: "router",
    description:
      "Classifies each task as low, medium or high complexity and runs the default agent with a matching model.",
    source: "router.py",
  },
  {
    name: "topic",
    description:
      "Classifies each task by topic and exposes only the HR, IT or Procurement tools it needs.",
    source: "topic.py",
  },
];
