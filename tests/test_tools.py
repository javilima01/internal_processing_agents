import json
import unittest

from langchain_core.language_models.fake_chat_models import (
    FakeMessagesListChatModel,
)
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool

from src.agents.base import BaseAgent
from src.base import ToolError
from src.tools import REGISTRY, TOOLS_BY_NAMESPACE


class FakeToolModel(FakeMessagesListChatModel):
    """Fake chat model that accepts bound tools without calling a provider."""

    def bind_tools(self, tools, **kwargs):
        return self


class RegistryTests(unittest.TestCase):
    def test_all_domains_are_registered(self):
        self.assertEqual(
            {tool.namespace for tool in REGISTRY},
            {"hr", "it", "procurement"},
        )
        self.assertEqual(len(TOOLS_BY_NAMESPACE["hr"]), 5)
        self.assertEqual(len(TOOLS_BY_NAMESPACE["it"]), 4)
        self.assertEqual(len(TOOLS_BY_NAMESPACE["procurement"]), 2)

    def test_schemas_are_json_serialisable(self):
        schemas = REGISTRY.schemas()
        self.assertEqual(len(schemas), 11)
        json.dumps(schemas)
        self.assertEqual(schemas[0]["type"], "function")

    def test_missing_required_argument(self):
        with self.assertRaisesRegex(ToolError, "Missing required argument"):
            REGISTRY.invoke("search_item", {})

    def test_unknown_argument_is_rejected(self):
        with self.assertRaisesRegex(ToolError, "Unknown argument"):
            REGISTRY.invoke("search_item", {"query": "mouse", "limit": 1})

    def test_unknown_tool(self):
        with self.assertRaisesRegex(ToolError, "Unknown tool"):
            REGISTRY.invoke("launch_rocket", {})

    def test_arguments_must_be_an_object(self):
        with self.assertRaisesRegex(ToolError, "must be an object"):
            REGISTRY.invoke("search_item", ["mouse"])


class LangGraphCompatibilityTests(unittest.TestCase):
    def test_every_tool_is_a_langchain_tool(self):
        for namespace, tools in TOOLS_BY_NAMESPACE.items():
            for tool in tools:
                self.assertIsInstance(tool, BaseTool)
                self.assertEqual(tool.namespace, namespace)
                self.assertEqual(tool.metadata, {"namespace": namespace})

    def test_langchain_invoke_and_pydantic_validation(self):
        tool = REGISTRY.get("search_item")
        result = tool.invoke({"query": "mouse"})
        self.assertEqual(result["items"][0]["name"], "Logitech MX 3459 Wireless Mouse")

        # In the LangChain path, validation/domain errors are returned as
        # tool output so an agent can recover and report them to the user.
        self.assertIn("Invalid tool arguments", tool.invoke({}))
        self.assertIn(
            "Invalid tool arguments",
            tool.invoke({"query": "mouse", "limit": 1}),
        )

        buy = REGISTRY.get("buy_item")
        self.assertIn(
            "Only 3 unit(s)",
            buy.invoke({"item": "ITM-003", "quantity": 9}),
        )

    def test_schema_comes_from_langchain(self):
        schema = REGISTRY.get("search_item").to_schema()
        self.assertEqual(schema["type"], "function")
        self.assertEqual(schema["function"]["name"], "search_item")
        self.assertIn(
            "Logitech MX 3459",
            schema["function"]["parameters"]["properties"]["query"]["description"],
        )

    def test_base_agent_accepts_domain_tools_directly(self):
        class HRAgent(BaseAgent):
            name = "hr-test"
            description = "HR test agent"
            tools = TOOLS_BY_NAMESPACE["hr"]
            model = FakeToolModel(responses=[AIMessage(content="ok")])

        agent = HRAgent(use_memory=False)
        self.assertEqual(len(agent.get_tools()), 5)
        self.assertTrue(all(isinstance(tool, BaseTool) for tool in agent.get_tools()))
        self.assertEqual(agent.chat("hello"), "ok")

    def test_agent_executes_domain_tool_end_to_end(self):
        class ProcurementAgent(BaseAgent):
            name = "procurement-test"
            description = "Procurement test agent"
            tools = TOOLS_BY_NAMESPACE["procurement"]
            model = FakeToolModel(
                responses=[
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "search_item",
                                "args": {"query": "mouse"},
                                "id": "call-1",
                                "type": "tool_call",
                            }
                        ],
                    ),
                    AIMessage(content="Found it."),
                ]
            )

        agent = ProcurementAgent()
        self.assertEqual(agent.chat("find a mouse"), "Found it.")

        tool_messages = [
            message
            for message in agent.get_messages()
            if isinstance(message, ToolMessage)
        ]
        self.assertEqual(len(tool_messages), 1)
        self.assertEqual(tool_messages[0].name, "search_item")
        self.assertIn("Logitech MX 3459 Wireless Mouse", tool_messages[0].content)

    def test_agent_receives_tool_errors_as_messages(self):
        class ProcurementAgent(BaseAgent):
            name = "procurement-error-test"
            description = "Procurement error test agent"
            tools = TOOLS_BY_NAMESPACE["procurement"]
            model = FakeToolModel(
                responses=[
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "buy_item",
                                "args": {"item": "ITM-003", "quantity": 99},
                                "id": "call-1",
                                "type": "tool_call",
                            }
                        ],
                    ),
                    AIMessage(content="The order could not be placed."),
                ]
            )

        agent = ProcurementAgent()
        self.assertEqual(
            agent.chat("order 99 tables"),
            "The order could not be placed.",
        )

        tool_messages = [
            message
            for message in agent.get_messages()
            if isinstance(message, ToolMessage)
        ]
        self.assertEqual(len(tool_messages), 1)
        self.assertIn("Only 3 unit(s)", tool_messages[0].content)


class ProcurementTests(unittest.TestCase):
    def test_search_by_full_name_returns_price(self):
        result = REGISTRY.invoke("search_item", {"query": "Logitech MX 3459"})
        self.assertEqual(result["count"], 1)
        item = result["items"][0]
        self.assertEqual(item["name"], "Logitech MX 3459 Wireless Mouse")
        self.assertAlmostEqual(item["price"], 89.99)
        self.assertEqual(item["currency"], "EUR")

    def test_search_is_case_insensitive_and_matches_categories(self):
        result = REGISTRY.invoke("search_item", {"query": "OFFICE"})
        self.assertEqual(result["count"], 2)
        self.assertEqual(
            {item["name"] for item in result["items"]},
            {"Oak Conference Table", "Ergonomic Office Chair"},
        )

    def test_search_without_matches_returns_empty_list(self):
        result = REGISTRY.invoke("search_item", {"query": "banana"})
        self.assertEqual(result, {"query": "banana", "count": 0, "items": []})

    def test_search_requires_text(self):
        with self.assertRaises(ToolError):
            REGISTRY.invoke("search_item", {"query": "  "})

    def test_buy_item_by_name(self):
        result = REGISTRY.invoke(
            "buy_item",
            {
                "item": "Logitech MX 3459",
                "quantity": 2,
                "shipping_address": "Calle Mayor 1, Madrid",
                "invoice_recipient": "sara.lopez@5uai.com",
            },
        )
        self.assertEqual(result["status"], "confirmed")
        self.assertTrue(result["simulated"])
        self.assertTrue(result["order_id"].startswith("ORD-"))
        self.assertEqual(result["item"]["name"], "Logitech MX 3459 Wireless Mouse")
        self.assertAlmostEqual(result["total"], 179.98)
        self.assertEqual(result["shipping_address"], "Calle Mayor 1, Madrid")
        self.assertEqual(result["invoice_recipient"], "sara.lopez@5uai.com")

    def test_buy_item_by_id(self):
        result = REGISTRY.invoke("buy_item", {"item": "ITM-002"})
        self.assertEqual(result["item"]["name"], "Organic Carrots (1 kg)")
        self.assertAlmostEqual(result["total"], 1.99)
        self.assertEqual(result["shipping_address"], "Home address on file")

    def test_buy_item_checks_stock(self):
        with self.assertRaisesRegex(ToolError, "Only 3 unit"):
            REGISTRY.invoke("buy_item", {"item": "ITM-003", "quantity": 4})

    def test_buy_item_rejects_ambiguous_name(self):
        with self.assertRaisesRegex(ToolError, "matches multiple items"):
            REGISTRY.invoke("buy_item", {"item": "office"})

    def test_buy_item_rejects_unknown_item(self):
        with self.assertRaisesRegex(ToolError, "No catalogue item matches"):
            REGISTRY.invoke("buy_item", {"item": "monitor"})

    def test_buy_item_rejects_invalid_quantity(self):
        with self.assertRaisesRegex(ToolError, "at least 1"):
            REGISTRY.invoke("buy_item", {"item": "ITM-001", "quantity": 0})


class HRTests(unittest.TestCase):
    def test_get_employee_info_by_email(self):
        result = REGISTRY.invoke(
            "get_employee_info", {"employee": "tom.becker@5uai.com"}
        )
        employee = result["employee"]
        self.assertEqual(employee["name"], "Tom Becker")
        self.assertEqual(employee["department"], "Engineering")
        self.assertEqual(employee["manager"]["name"], "Sara Lopez")

    def test_get_employee_info_by_id(self):
        result = REGISTRY.invoke("get_employee_info", {"employee": "EMP-001"})
        self.assertEqual(result["employee"]["role"], "Chief Executive Officer")
        self.assertIsNone(result["employee"]["manager"])

    def test_get_employee_info_unknown(self):
        with self.assertRaisesRegex(ToolError, "No employee found"):
            REGISTRY.invoke("get_employee_info", {"employee": "nobody"})

    def test_list_employees_by_department(self):
        result = REGISTRY.invoke("list_employees", {"department": "Engineering"})
        self.assertEqual(result["count"], 3)
        self.assertEqual(
            {employee["name"] for employee in result["employees"]},
            {"David Chen", "Sara Lopez", "Tom Becker"},
        )

    def test_list_all_employees(self):
        result = REGISTRY.invoke("list_employees")
        self.assertEqual(result["count"], 10)
        self.assertEqual(result["department"], "all")

    def test_list_employees_unknown_department(self):
        with self.assertRaisesRegex(ToolError, "Known departments"):
            REGISTRY.invoke("list_employees", {"department": "Legal"})

    def test_organigram(self):
        result = REGISTRY.invoke("get_organigram")
        self.assertEqual(result["headcount"], 10)
        self.assertEqual(result["company"], "5uai")
        self.assertEqual(len(result["org_chart"]), 1)
        root = result["org_chart"][0]
        self.assertEqual(root["name"], "Alice Martin")
        self.assertEqual(len(root["reports"]), 4)

    def test_payroll_for_specific_month(self):
        result = REGISTRY.invoke(
            "get_employee_payroll",
            {"employee": "tom.becker@5uai.com", "month": "2026-09"},
        )
        self.assertEqual(result["period"], "2026-09")
        self.assertEqual(result["status"], "paid")
        self.assertEqual(result["pay_date"], "2026-09-25")
        self.assertAlmostEqual(result["gross"], 5200.0)
        self.assertAlmostEqual(result["net"], 3406.0)
        self.assertEqual(result["bank_account"], "****4821")

    def test_payroll_accepts_month_name(self):
        result = REGISTRY.invoke(
            "get_employee_payroll",
            {"employee": "EMP-004", "month": "September"},
        )
        self.assertTrue(result["period"].endswith("-09"))
        self.assertEqual(result["status"], "paid")

    def test_payroll_future_month_is_scheduled(self):
        result = REGISTRY.invoke(
            "get_employee_payroll",
            {"employee": "EMP-004", "month": "2099-01"},
        )
        self.assertEqual(result["status"], "scheduled")

    def test_payroll_invalid_month(self):
        with self.assertRaisesRegex(ToolError, "Could not understand month"):
            REGISTRY.invoke(
                "get_employee_payroll",
                {"employee": "EMP-004", "month": "whenever"},
            )

    def test_send_invoice_to_employee(self):
        result = REGISTRY.invoke(
            "send_invoice",
            {
                "recipient": "EMP-003",
                "amount": 179.99,
                "description": "Logitech MX 3459 mouse",
            },
        )
        self.assertTrue(result["sent"])
        self.assertTrue(result["simulated"])
        self.assertTrue(result["invoice_id"].startswith("INV-"))
        self.assertEqual(result["recipient"]["email"], "sara.lopez@5uai.com")
        self.assertAlmostEqual(result["amount"], 179.99)

    def test_send_invoice_to_external_address(self):
        result = REGISTRY.invoke(
            "send_invoice",
            {
                "recipient": "billing@vendor.example",
                "amount": 42,
                "description": "External invoice",
                "currency": "usd",
            },
        )
        self.assertEqual(result["recipient"]["email"], "billing@vendor.example")
        self.assertIsNone(result["recipient"]["name"])
        self.assertEqual(result["currency"], "USD")

    def test_send_invoice_rejects_bad_recipient(self):
        with self.assertRaisesRegex(ToolError, "neither a known employee"):
            REGISTRY.invoke(
                "send_invoice",
                {
                    "recipient": "my manager",
                    "amount": 10,
                    "description": "Test",
                },
            )

    def test_send_invoice_rejects_non_positive_amount(self):
        with self.assertRaisesRegex(ToolError, "greater than zero"):
            REGISTRY.invoke(
                "send_invoice",
                {
                    "recipient": "EMP-003",
                    "amount": 0,
                    "description": "Test",
                },
            )


class ITTests(unittest.TestCase):
    def test_get_system_version(self):
        result = REGISTRY.invoke("get_system_version")
        for key in (
            "hostname",
            "operating_system",
            "os_release",
            "os_version",
            "architecture",
            "python_version",
        ):
            self.assertTrue(result[key])
            self.assertIsInstance(result[key], str)

    def test_get_system_state(self):
        result = REGISTRY.invoke("get_system_state")
        self.assertIn(result["status"], {"healthy", "warning", "critical"})
        self.assertGreater(result["disk"]["total_gb"], 0)
        self.assertGreaterEqual(result["disk"]["percent_used"], 0)
        self.assertLessEqual(result["disk"]["percent_used"], 100)
        self.assertTrue(result["warnings"])

    def test_reboot_requires_confirmation(self):
        result = REGISTRY.invoke("reboot_pc")
        self.assertFalse(result["scheduled"])
        self.assertTrue(result["requires_confirmation"])
        self.assertTrue(result["simulated"])

    def test_reboot_with_confirmation_is_simulated(self):
        result = REGISTRY.invoke("reboot_pc", {"confirm": True, "delay_seconds": 30})
        self.assertTrue(result["scheduled"])
        self.assertTrue(result["simulated"])
        self.assertIn("nothing was actually rebooted", result["message"])

    def test_reboot_rejects_invalid_delay(self):
        with self.assertRaisesRegex(ToolError, "negative"):
            REGISTRY.invoke("reboot_pc", {"confirm": True, "delay_seconds": -1})

    def test_update_instructions_for_windows(self):
        result = REGISTRY.invoke(
            "get_update_instructions", {"operating_system": "Windows 11"}
        )
        self.assertEqual(result["operating_system"], "Windows")
        self.assertTrue(result["steps"])

    def test_update_instructions_for_default_platform(self):
        result = REGISTRY.invoke("get_update_instructions")
        self.assertIn(result["operating_system"], {"Windows", "macOS", "Linux"})

    def test_update_instructions_unknown_platform(self):
        with self.assertRaisesRegex(ToolError, "Unsupported operating system"):
            REGISTRY.invoke(
                "get_update_instructions", {"operating_system": "Solaris"}
            )


if __name__ == "__main__":
    unittest.main()
