from __future__ import annotations

import sys
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

# Allow running this suite from either src/backend or the repository root.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

AGENT_MODULES: dict[str, str] = {
    "echo_agent.py": """
        class Agent:
            name = "echo"
            description = "Echoes its parameters back."

            def run(self, parameters):
                return {"echo": parameters}
    """,
    "redirect_agent.py": """
        class RedirectAgent:
            name = "redirect"
            description = "Waits for one redirected instruction."

            async def run(self, parameters, session):
                instruction = await session.receive_instruction()
                return {
                    "initial": parameters,
                    "redirect": instruction,
                }
    """,
    "slow_agent.py": """
        import asyncio

        class SlowAgent:
            name = "slow"
            description = "Runs until it is stopped."

            async def run(self, parameters):
                while True:
                    await asyncio.sleep(0.05)
    """,
    "graph_agent.py": """
        import asyncio

        class GraphAgent:
            name = "graph"
            description = "Fake LangGraph-style agent."

            def __init__(self):
                self._history = []

            async def ainvoke(self, input, **kwargs):
                await asyncio.sleep(0.2)
                self._history.append(input)
                return {
                    "messages": list(self._history),
                    "last": input,
                }

            @staticmethod
            def extract_text(result):
                return str(result.get("last", ""))
    """,
    "factory_agent.py": """
        AGENT_NAME = "factory"

        class FactoryAgent:
            async def run(self, parameters):
                return {"factory": True, "parameters": parameters}

        def create_agent():
            return FactoryAgent()
    """,
    "multi_agent.py": """
        class FirstAgent:
            name = "first"
            description = "First agent in a shared module."

            async def run(self, parameters):
                return {"agent": "first", "parameters": parameters}

        class SecondAgent:
            name = "second"
            description = "Second agent in a shared module."

            async def run(self, parameters):
                return {"agent": "second", "parameters": parameters}
    """,
    "broken_agent.py": """
        raise RuntimeError("this module cannot be imported")
    """,
    "_private_helper.py": """
        class PrivateHelperAgent:
            async def run(self, parameters):
                return parameters
    """,
}


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    agents_dir = tmp_path_factory.mktemp("agents")
    for filename, source in AGENT_MODULES.items():
        (agents_dir / filename).write_text(textwrap.dedent(source), encoding="utf-8")

    app = create_app(Settings(agents_dir=agents_dir))
    with TestClient(app) as test_client:
        yield test_client


def wait_for_status(
    client: TestClient,
    run_id: str,
    statuses: set[str],
    timeout: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/agents/{run_id}/status")
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in statuses:
            return last
        time.sleep(0.01)
    raise AssertionError(f"Run {run_id} did not reach {statuses}; last status: {last}")


def start(
    client: TestClient, agent: str, parameters: dict[str, Any] | None = None
) -> dict[str, Any]:
    response = client.post(
        f"/agents/{agent}/start",
        json={"parameters": parameters or {}},
    )
    assert response.status_code == 202, response.text
    return response.json()


def test_lists_discovered_agents(client: TestClient) -> None:
    response = client.get("/agents")
    assert response.status_code == 200, response.text

    agents = {agent["name"]: agent for agent in response.json()}
    assert {"echo", "redirect", "slow", "graph", "factory", "first", "second"} <= (
        set(agents)
    )
    assert "broken_agent" not in agents
    assert "private_helper" not in agents
    assert agents["echo"]["description"] == "Echoes its parameters back."
    assert agents["echo"]["source"] == "echo_agent.py"


def test_start_and_fetch_completed_run(client: TestClient) -> None:
    started = start(client, "echo", {"message": "hello"})
    assert started["agent"] == "echo"
    assert started["status"] in {"running", "completed"}

    finished = wait_for_status(client, started["id"], {"completed", "failed"})
    assert finished["status"] == "completed"
    assert finished["result"] == {"echo": {"message": "hello"}}
    assert finished["error"] is None
    assert finished["finished_at"] is not None


def test_start_agent_by_module_alias(client: TestClient) -> None:
    started = start(client, "echo_agent", {"value": 1})
    finished = wait_for_status(client, started["id"], {"completed"})
    assert finished["result"] == {"echo": {"value": 1}}


def test_redirect_custom_agent_session(client: TestClient) -> None:
    started = start(client, "redirect", {"step": 1})
    run_id = started["id"]

    response = client.post(
        f"/agents/{run_id}/redirect",
        json={"instruction": "focus on salary data"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["redirects"][0]["instruction"] == "focus on salary data"

    finished = wait_for_status(client, run_id, {"completed", "failed"})
    assert finished["status"] == "completed"
    assert finished["result"] == {
        "initial": {"step": 1},
        "redirect": "focus on salary data",
    }


def test_redirect_langgraph_style_agent_queues_follow_up(
    client: TestClient,
) -> None:
    started = start(client, "graph", {"message": "hello"})
    run_id = started["id"]

    response = client.post(
        f"/agents/{run_id}/redirect",
        json={"instruction": "look at procurement instead"},
    )
    assert response.status_code == 200, response.text

    finished = wait_for_status(client, run_id, {"completed", "failed"})
    assert finished["status"] == "completed"
    assert finished["result"]["text"] == "look at procurement instead"
    assert finished["result"]["messages"] == [
        "hello",
        "look at procurement instead",
    ]


def test_stop_running_agent(client: TestClient) -> None:
    started = start(client, "slow")
    run_id = started["id"]

    response = client.post(f"/agents/{run_id}/stop")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "stopped"

    status_response = client.get(f"/agents/{run_id}/status")
    assert status_response.status_code == 200
    assert status_response.json()["status"] == "stopped"

    again = client.post(f"/agents/{run_id}/stop")
    assert again.status_code == 409


def test_redirect_requires_agent_support(client: TestClient) -> None:
    started = start(client, "slow")
    run_id = started["id"]

    response = client.post(
        f"/agents/{run_id}/redirect",
        json={"instruction": "change direction"},
    )
    assert response.status_code == 409, response.text
    assert "does not support redirects" in response.json()["detail"]

    client.post(f"/agents/{run_id}/stop")


def test_terminal_run_cannot_be_controlled(client: TestClient) -> None:
    started = start(client, "echo", {"message": "done"})
    run_id = started["id"]
    wait_for_status(client, run_id, {"completed"})

    stop_response = client.post(f"/agents/{run_id}/stop")
    assert stop_response.status_code == 409

    redirect_response = client.post(
        f"/agents/{run_id}/redirect",
        json={"instruction": "too late"},
    )
    assert redirect_response.status_code == 409


def test_factory_and_multi_agent_modules(client: TestClient) -> None:
    factory = start(client, "factory", {"x": 1})
    factory_result = wait_for_status(client, factory["id"], {"completed"})
    assert factory_result["result"] == {
        "factory": True,
        "parameters": {"x": 1},
    }

    second = start(client, "second", {"y": 2})
    second_result = wait_for_status(client, second["id"], {"completed"})
    assert second_result["result"] == {
        "agent": "second",
        "parameters": {"y": 2},
    }


def test_unknown_agent_and_run(client: TestClient) -> None:
    missing_agent = client.post("/agents/nope/start", json={"parameters": {}})
    assert missing_agent.status_code == 404

    missing_run = client.get("/agents/nope/status")
    assert missing_run.status_code == 404


def test_broken_agent_returns_unprocessable_entity(client: TestClient) -> None:
    response = client.post("/agents/broken_agent/start", json={"parameters": {}})
    assert response.status_code == 422, response.text
    assert "could not be imported" in response.json()["detail"]


def test_redirect_validation(client: TestClient) -> None:
    started = start(client, "slow")
    run_id = started["id"]

    response = client.post(f"/agents/{run_id}/redirect", json={"instruction": "   "})
    assert response.status_code == 422

    unknown_field = client.post(
        f"/agents/{run_id}/redirect",
        json={"instruction": "valid", "extra": True},
    )
    assert unknown_field.status_code == 422

    client.post(f"/agents/{run_id}/stop")
