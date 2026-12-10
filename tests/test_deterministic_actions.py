"""Stable mock references and exact dataset answers, without provider calls."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from src.data import load_dataset
from src.tools import ALL_TOOLS, REGISTRY


ROOT = Path(__file__).resolve().parents[1]


class DeterministicActionTests(unittest.TestCase):
    def test_order_id_survives_clock_changes(self):
        with patch("src.tools.procurement.tools.datetime") as clock:
            clock.now.side_effect = [
                datetime(2026, 12, 10, tzinfo=timezone.utc),
                datetime(2030, 1, 1, tzinfo=timezone.utc),
            ]
            first = REGISTRY.invoke("buy_item", {"item": "ITM-001"})
            second = REGISTRY.invoke("buy_item", {"item": "ITM-001"})
        self.assertEqual(first["order_id"], second["order_id"])
        self.assertNotEqual(first["placed_at"], second["placed_at"])
        self.assertIn(first["order_id"], first["message"])

    def test_order_normalizes_aliases_address_and_invoice_routing(self):
        first = REGISTRY.invoke("buy_item", {"item": "ITM-001"})
        second = REGISTRY.invoke("buy_item", {
            "item": "Logitech MX 3459", "quantity": 1,
            "shipping_address": "  HOME  address on file  ",
            "invoice_recipient": "EMP-003",
        })
        self.assertEqual(first["order_id"], second["order_id"])

    def test_order_id_distinguishes_purchase_details(self):
        variants = [
            {"item": "ITM-001"},
            {"item": "ITM-002"},
            {"item": "ITM-001", "quantity": 2},
            {"item": "ITM-001", "shipping_address": "Calle Mayor 1, Madrid"},
        ]
        ids = [REGISTRY.invoke("buy_item", args)["order_id"] for args in variants]
        for field in ("price", "currency"):
            catalogue = load_dataset("procurement_items.json")
            if field == "price":
                catalogue["items"][0]["price"] = 90
            else:
                catalogue["currency"] = "USD"
            with patch("src.tools.procurement.tools._catalogue", return_value=catalogue):
                ids.append(REGISTRY.invoke("buy_item", variants[0])["order_id"])
        self.assertEqual(len(set(ids)), len(ids))

    def test_invoice_id_survives_clock_changes(self):
        args = {"recipient": "EMP-003", "amount": 42, "description": "Consulting"}
        with patch("src.tools.hr.tools.datetime") as clock:
            clock.now.side_effect = [
                datetime(2026, 12, 10, tzinfo=timezone.utc),
                datetime(2030, 1, 1, tzinfo=timezone.utc),
            ]
            first = REGISTRY.invoke("send_invoice", args)
            second = REGISTRY.invoke("send_invoice", args)
        self.assertEqual(first["invoice_id"], second["invoice_id"])
        self.assertNotEqual(first["sent_at"], second["sent_at"])
        self.assertIn(first["invoice_id"], first["message"])

    def test_invoice_normalizes_recipient_amount_currency_and_whitespace(self):
        first = REGISTRY.invoke("send_invoice", {
            "recipient": "EMP-003", "amount": 42,
            "description": "Consulting services",
        })
        for recipient in ("Sara Lopez", "SARA.LOPEZ@5UAI.COM"):
            with self.subTest(recipient=recipient):
                second = REGISTRY.invoke("send_invoice", {
                    "recipient": recipient, "amount": 42.004, "currency": " eur ",
                    "description": "  Consulting   services  ",
                })
                self.assertEqual(first["invoice_id"], second["invoice_id"])

    def test_invoice_id_distinguishes_invoice_details(self):
        args = {"recipient": "EMP-003", "amount": 42, "description": "Consulting"}
        variants = [
            args, {**args, "recipient": "EMP-005"}, {**args, "amount": 43},
            {**args, "currency": "USD"}, {**args, "description": "Equipment"},
        ]
        ids = [REGISTRY.invoke("send_invoice", entry)["invoice_id"] for entry in variants]
        self.assertEqual(len(set(ids)), len(ids))

    def test_ids_are_stable_across_processes(self):
        script = (
            "import json; from src.tools import REGISTRY; "
            "print(json.dumps(["
            "REGISTRY.invoke('buy_item', {'item': 'ITM-001'})['order_id'], "
            "REGISTRY.invoke('send_invoice', {'recipient': 'EMP-003', "
            "'amount': 42, 'description': 'Consulting'})['invoice_id']]))"
        )
        expected = [
            REGISTRY.invoke("buy_item", {"item": "ITM-001"})["order_id"],
            REGISTRY.invoke("send_invoice", {
                "recipient": "EMP-003", "amount": 42, "description": "Consulting",
            })["invoice_id"],
        ]
        for seed in ("12", "99"):
            with self.subTest(hash_seed=seed):
                output = subprocess.check_output(
                    [sys.executable, "-c", script], cwd=ROOT, text=True,
                    env={**os.environ, "PYTHONHASHSEED": seed}, timeout=15,
                )
                self.assertEqual(json.loads(output), expected)


class DatasetReferenceTests(unittest.TestCase):
    def test_all_dataset_references_match_tools(self):
        order_pattern = re.compile(
            r"Mock order confirmed: (\d+) x (ITM-\d+) .*?shipping to (.*?)\. "
            r"Order ID: (ORD-[A-F0-9]{24})\."
        )
        invoice_pattern = re.compile(
            r"Mock invoice for (\d+\.\d+) ([A-Z]{3}) covering (.*?) "
            r"sent to ([^\s]+)\. Invoice ID: (INV-[A-F0-9]{24})\."
        )
        namespaces = {tool.name: tool.namespace for tool in ALL_TOOLS}
        seen_tasks = set()
        orders = invoices = 0
        for group in ("hr", "it", "procurement", "combined"):
            path = ROOT / "datasets" / f"{group}.jsonl"
            entries = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(len(entries), 25)
            for entry in entries:
                with self.subTest(file=path.name, task=entry["task"]):
                    self.assertEqual(set(entry), {"task", "result", "complexity", "tools"})
                    self.assertNotIn(entry["task"], seen_tasks)
                    seen_tasks.add(entry["task"])
                    self.assertIn(entry["complexity"], {"low", "medium"})
                    groups = {namespaces[name] for name in entry["tools"]}
                    if group == "combined":
                        self.assertGreaterEqual(len(groups), 2)
                    else:
                        self.assertEqual(groups, {group})
                    result = entry["result"]
                    self.assertNotIn("YYYYMMDD", result)
                    self.assertNotIn("Include the order_id", result)
                    self.assertNotIn("Include the invoice_id", result)
                    for quantity, item, address, reference in order_pattern.findall(result):
                        order = REGISTRY.invoke("buy_item", {
                            "item": item, "quantity": int(quantity),
                            "shipping_address": address,
                        })
                        self.assertEqual(order["order_id"], reference)
                        orders += 1
                    for amount, currency, description, recipient, reference in invoice_pattern.findall(result):
                        self.assertIn(f'Use the exact invoice description "{description}".', entry["task"])
                        invoice = REGISTRY.invoke("send_invoice", {
                            "recipient": recipient, "amount": float(amount),
                            "currency": currency, "description": description,
                        })
                        self.assertEqual(invoice["invoice_id"], reference)
                        invoices += 1
        self.assertEqual(len(seen_tasks), 100)
        self.assertEqual(orders, 28)
        self.assertEqual(invoices, 16)


if __name__ == "__main__":
    unittest.main()
