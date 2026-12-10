"""Procurement tools backed by the mock catalogue in ``datasets/procurement_items.json``."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ...base import Tool, ToolError, tool
from ...data import load_dataset
from .._ids import stable_action_id

DATASET = "procurement_items.json"


def _catalogue() -> dict[str, Any]:
    return load_dataset(DATASET)


def _searchable_text(item: dict[str, Any]) -> str:
    return f"{item['id']} {item['name']} {item['category']}".lower()


def _item_result(item: dict[str, Any], currency: str) -> dict[str, Any]:
    return {
        "id": item["id"],
        "name": item["name"],
        "price": float(item["price"]),
        "currency": currency,
        "category": item["category"],
        "in_stock": item["stock"] > 0,
        "stock": item["stock"],
    }


def _resolve_item(
    text: str, items: list[dict[str, Any]]
) -> dict[str, Any]:
    needle = text.strip().lower()
    if not needle:
        raise ToolError("item must not be empty. Use search_item first.")

    for item in items:
        if item["id"].lower() == needle:
            return item

    exact = [item for item in items if item["name"].lower() == needle]
    if len(exact) == 1:
        return exact[0]

    tokens = [token for token in re.split(r"\s+", needle) if token]
    compact = "".join(tokens)
    matches = []
    for item in items:
        haystack = _searchable_text(item)
        if all(token in haystack for token in tokens) or compact in haystack.replace(" ", ""):
            matches.append(item)

    if len(matches) == 1:
        return matches[0]
    if not matches:
        names = "; ".join(f"{item['id']} - {item['name']}" for item in items)
        raise ToolError(
            f"No catalogue item matches '{text}'. Available items: {names}."
        )

    options = ", ".join(f"{item['id']} ({item['name']})" for item in matches)
    raise ToolError(
        f"'{text}' matches multiple items: {options}. Pass a specific item id."
    )


@tool(
    namespace="procurement",
    description=(
        "Search the procurement catalogue by free text (item name, category or "
        "item id). Returns every match with its full name and price."
    ),
    parameter_descriptions={
        "query": (
            "Search text, e.g. 'Logitech MX 3459', 'mouse', 'chair' or 'groceries'. "
            "All words must match the item."
        )
    },
)
def search_item(query: str) -> dict[str, Any]:
    """Search the mock catalogue by string."""
    text = query.strip()
    if not text:
        raise ToolError("query must not be empty.")

    tokens = [token for token in re.split(r"\s+", text.lower()) if token]
    compact = "".join(tokens)
    catalogue = _catalogue()
    currency = catalogue["currency"]

    matches = []
    for item in catalogue["items"]:
        haystack = _searchable_text(item)
        if all(token in haystack for token in tokens) or compact in haystack.replace(" ", ""):
            matches.append(_item_result(item, currency))

    matches.sort(key=lambda item: (item["category"], item["name"]))
    return {"query": text, "count": len(matches), "items": matches}


@tool(
    namespace="procurement",
    description=(
        "Buy an item from the procurement catalogue. Resolves the item by id or "
        "name, checks stock and returns a mock order confirmation with the total. "
        "The order id is deterministic for the resolved item, quantity, price, "
        "currency and delivery address; invoice routing does not affect it. "
        "This does not send an invoice; use send_invoice for that."
    ),
    parameter_descriptions={
        "item": (
            "Item id from search_item (e.g. 'ITM-001') or the full/partial item "
            "name (e.g. 'Logitech MX 3459')."
        ),
        "quantity": "Number of units to order. Must be at least 1.",
        "shipping_address": (
            "Delivery address. Defaults to the buyer's home address on file."
        ),
        "invoice_recipient": (
            "Employee id, name or email that should receive the invoice. "
            "Returned on the order so it can be sent with send_invoice."
        ),
    },
)
def buy_item(
    item: str,
    quantity: int = 1,
    shipping_address: str | None = None,
    invoice_recipient: str | None = None,
) -> dict[str, Any]:
    """Create a mock order with a stable purchase reference."""
    if quantity < 1:
        raise ToolError("quantity must be at least 1.")

    catalogue = _catalogue()
    currency = catalogue["currency"]
    selected = _resolve_item(item, catalogue["items"])

    if quantity > selected["stock"]:
        raise ToolError(
            f"Only {selected['stock']} unit(s) of {selected['name']} are in stock."
        )

    unit_price = float(selected["price"])
    total = round(unit_price * quantity, 2)
    now = datetime.now(timezone.utc)

    address = (
        shipping_address.strip()
        if shipping_address and shipping_address.strip()
        else "Home address on file"
    )
    invoice_to = (
        invoice_recipient.strip()
        if invoice_recipient and invoice_recipient.strip()
        else None
    )
    order_id = stable_action_id(
        "ORD",
        item_id=selected["id"],
        quantity=quantity,
        unit_price=f"{unit_price:.2f}",
        currency=currency,
        shipping_address=" ".join(address.split()).casefold(),
    )

    return {
        "order_id": order_id,
        "status": "confirmed",
        "simulated": True,
        "placed_at": now.isoformat(timespec="seconds"),
        "item": {
            "id": selected["id"],
            "name": selected["name"],
            "quantity": quantity,
            "unit_price": unit_price,
            "currency": currency,
        },
        "total": total,
        "currency": currency,
        "shipping_address": address,
        "invoice_recipient": invoice_to,
        "estimated_delivery": (date.today() + timedelta(days=5)).isoformat(),
        "message": (
            f"Mock order {order_id} confirmed for {quantity} x {selected['name']} "
            f"({total:.2f} {currency})."
        ),
    }


TOOLS: list[Tool] = [
    search_item,
    buy_item,
]
