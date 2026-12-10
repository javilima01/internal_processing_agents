"""HR tools backed by the mock employee directory in ``datasets/employees.json``."""

from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any

from ...base import Tool, ToolError, tool
from ...data import load_dataset
from .._ids import stable_action_id

DATASET = "employees.json"

_MONTH_NAMES = {
    name.lower(): index
    for index, name in enumerate(calendar.month_name)
    if name
}
_MONTH_NAMES.update(
    {
        name.lower(): index
        for index, name in enumerate(calendar.month_abbr)
        if name
    }
)
_MONTH_NAMES["sept"] = 9


def _directory() -> dict[str, Any]:
    return load_dataset(DATASET)


def _employees() -> list[dict[str, Any]]:
    return _directory()["employees"]


def _lookup_employee(
    query: str, employees: list[dict[str, Any]]
) -> dict[str, Any] | None:
    needle = query.strip().lower()
    if not needle:
        return None

    for employee in employees:
        if needle in (employee["id"].lower(), employee["email"].lower()):
            return employee

    exact = [employee for employee in employees if employee["name"].lower() == needle]
    if len(exact) == 1:
        return exact[0]

    matches = [employee for employee in employees if needle in employee["name"].lower()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        options = ", ".join(
            f"{employee['name']} ({employee['id']})" for employee in matches
        )
        raise ToolError(
            f"'{query}' matches several employees: {options}. "
            "Please use the employee id or email."
        )
    return None


def _find_employee(
    query: str, employees: list[dict[str, Any]]
) -> dict[str, Any]:
    employee = _lookup_employee(query, employees)
    if employee is None:
        raise ToolError(
            f"No employee found for '{query}'. "
            "Use list_employees to see the available employees."
        )
    return employee


def _public_info(
    employee: dict[str, Any], employees: list[dict[str, Any]]
) -> dict[str, Any]:
    manager = next(
        (
            other
            for other in employees
            if other["id"] == employee.get("manager_id")
        ),
        None,
    )
    return {
        "id": employee["id"],
        "name": employee["name"],
        "email": employee["email"],
        "department": employee["department"],
        "role": employee["role"],
        "location": employee["location"],
        "start_date": employee["start_date"],
        "manager": None
        if manager is None
        else {
            "id": manager["id"],
            "name": manager["name"],
            "email": manager["email"],
        },
    }


def _parse_month(value: str) -> tuple[int, int]:
    """Parse ``2026-09``, ``09/2026``, ``September 2026`` or ``September``."""
    text = value.strip()
    if not text:
        raise ToolError(
            "month is required, for example '2026-09', 'September 2026' or 'September'."
        )

    match = re.fullmatch(r"(\d{4})[-/](\d{1,2})", text)
    if match:
        year, month = int(match.group(1)), int(match.group(2))
    else:
        match = re.fullmatch(r"(\d{1,2})[-/](\d{4})", text)
        if match:
            month, year = int(match.group(1)), int(match.group(2))
        else:
            match = re.fullmatch(r"([A-Za-z]+)(?:\s+(\d{4}))?", text)
            if match is None or match.group(1).lower() not in _MONTH_NAMES:
                raise ToolError(
                    f"Could not understand month '{value}'. "
                    "Use '2026-09', 'September 2026' or 'September'."
                )
            month = _MONTH_NAMES[match.group(1).lower()]
            if match.group(2):
                year = int(match.group(2))
            else:
                # A bare month means the most recent occurrence of that month.
                now = datetime.now()
                year = now.year if month <= now.month else now.year - 1

    if not 1 <= month <= 12:
        raise ToolError(f"Invalid month number {month} in '{value}'.")
    return year, month


def _resolve_recipient(
    recipient: str, employees: list[dict[str, Any]]
) -> dict[str, Any]:
    text = recipient.strip()
    employee = _lookup_employee(text, employees)
    if employee is not None:
        return {
            "name": employee["name"],
            "email": employee["email"],
            "employee_id": employee["id"],
        }
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text):
        return {"name": None, "email": text, "employee_id": None}
    raise ToolError(
        f"Recipient '{recipient}' is neither a known employee nor a valid email address."
    )


@tool(
    namespace="hr",
    description=(
        "Look up an employee's profile (role, department, manager, location and "
        "start date) by employee id, work email or name."
    ),
    parameter_descriptions={
        "employee": "Employee id (e.g. EMP-004), work email or full/partial name."
    },
)
def get_employee_info(employee: str) -> dict[str, Any]:
    """Return the public profile of a single employee."""
    employees = _employees()
    match = _find_employee(employee, employees)
    return {"employee": _public_info(match, employees)}


@tool(
    namespace="hr",
    description=(
        "Return the company organigram: the full reporting tree with every "
        "employee, their role and who reports to whom."
    ),
)
def get_organigram() -> dict[str, Any]:
    """Return the company reporting tree."""
    directory = _directory()
    employees = directory["employees"]
    employee_ids = {employee["id"] for employee in employees}

    reports: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
    for employee in employees:
        reports[employee.get("manager_id")].append(employee)

    def node(employee: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": employee["id"],
            "name": employee["name"],
            "role": employee["role"],
            "department": employee["department"],
            "reports": [
                node(report)
                for report in sorted(
                    reports[employee["id"]], key=lambda item: item["name"]
                )
            ],
        }

    roots = sorted(
        (
            employee
            for employee in employees
            if not employee.get("manager_id")
            or employee["manager_id"] not in employee_ids
        ),
        key=lambda employee: employee["name"],
    )
    if not roots:
        raise ToolError("The employee directory has no root employee.")

    return {
        "company": directory["company"],
        "headcount": len(employees),
        "departments": sorted({employee["department"] for employee in employees}),
        "org_chart": [node(root) for root in roots],
    }


@tool(
    namespace="hr",
    description=(
        "Send an invoice by email to an employee or external address. This is a "
        "mock integration: the invoice is validated and a confirmation is "
        "returned, but no real email is sent. The invoice id is deterministic "
        "for the resolved recipient, rounded amount, currency and description."
    ),
    parameter_descriptions={
        "recipient": "Employee id, name or email address of the recipient.",
        "amount": "Invoice amount before taxes. Must be greater than zero.",
        "description": "What the invoice covers (e.g. 'Logitech MX 3459 mouse').",
        "currency": "Three-letter ISO currency code. Defaults to EUR.",
    },
)
def send_invoice(
    recipient: str,
    amount: float,
    description: str,
    currency: str = "EUR",
) -> dict[str, Any]:
    """Create and 'send' a mock invoice with a stable action reference."""
    if amount <= 0:
        raise ToolError("amount must be greater than zero.")
    if not description.strip():
        raise ToolError("description must not be empty.")

    currency_code = currency.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency_code):
        raise ToolError("currency must be a three-letter code such as EUR or USD.")

    employees = _employees()
    target = _resolve_recipient(recipient, employees)

    rounded_amount = round(float(amount), 2)
    invoice_description = description.strip()
    invoice_id = stable_action_id(
        "INV",
        recipient=target["email"].casefold(),
        amount=f"{rounded_amount:.2f}",
        currency=currency_code,
        description=" ".join(invoice_description.split()),
    )
    now = datetime.now(timezone.utc)

    return {
        "sent": True,
        "simulated": True,
        "invoice_id": invoice_id,
        "recipient": target,
        "amount": rounded_amount,
        "currency": currency_code,
        "description": invoice_description,
        "sent_at": now.isoformat(timespec="seconds"),
        "message": (
            f"Invoice {invoice_id} sent to {target['email']} "
            "(mock delivery; no real email was sent)."
        ),
    }


@tool(
    namespace="hr",
    description=(
        "Get an employee's payroll details and payment status for a given month. "
        "Use this for questions such as 'where is my September payroll?'."
    ),
    parameter_descriptions={
        "employee": "Employee id (e.g. EMP-004), work email or full/partial name.",
        "month": (
            "Payroll period as 'YYYY-MM' (e.g. '2026-09'), 'September 2026' or "
            "'September'. A month without a year refers to its most recent occurrence."
        ),
    },
)
def get_employee_payroll(employee: str, month: str) -> dict[str, Any]:
    """Return gross/net pay and payment status for one month."""
    directory = _directory()
    employees = directory["employees"]
    match = _find_employee(employee, employees)
    year, month_number = _parse_month(month)

    today = date.today()
    period = (year, month_number)
    current = (today.year, today.month)
    pay_date = date(year, month_number, 25)

    if period < current or (period == current and today.day >= pay_date.day):
        status = "paid"
    elif period == current:
        status = "processing"
    else:
        status = "scheduled"

    gross = float(match["monthly_salary"])
    income_tax = round(gross * 0.28, 2)
    social_security = round(gross * 0.065, 2)
    total_deductions = round(income_tax + social_security, 2)
    net = round(gross - total_deductions, 2)
    currency = directory.get("currency", "EUR")

    if status == "paid":
        note = (
            f"Payroll was paid on {pay_date.isoformat()} to the bank account "
            f"ending {match['bank_account_last4']}."
        )
    elif status == "processing":
        note = f"Payroll is being processed and is due on {pay_date.isoformat()}."
    else:
        note = f"Payroll is scheduled for {pay_date.isoformat()}."

    return {
        "employee": {
            "id": match["id"],
            "name": match["name"],
            "email": match["email"],
            "department": match["department"],
        },
        "period": f"{year:04d}-{month_number:02d}",
        "status": status,
        "pay_date": pay_date.isoformat(),
        "currency": currency,
        "gross": gross,
        "deductions": {
            "income_tax": income_tax,
            "social_security": social_security,
            "total": total_deductions,
        },
        "net": net,
        "bank_account": f"****{match['bank_account_last4']}",
        "note": note,
    }


@tool(
    namespace="hr",
    description=(
        "List company employees, optionally filtered by department. Returns id, "
        "name, email, department and role for each person."
    ),
    parameter_descriptions={
        "department": (
            "Optional department name or fragment, e.g. 'Engineering' or 'People'. "
            "Omit to list everyone."
        )
    },
)
def list_employees(department: str | None = None) -> dict[str, Any]:
    """List employees, optionally filtered by department."""
    employees = _employees()

    if department is not None and department.strip():
        needle = department.strip().lower()
        selected = [
            employee
            for employee in employees
            if needle in employee["department"].lower()
        ]
        if not selected:
            departments = sorted({employee["department"] for employee in employees})
            raise ToolError(
                f"No employees in department '{department}'. "
                f"Known departments: {', '.join(departments)}."
            )
    else:
        selected = list(employees)

    selected.sort(key=lambda employee: (employee["department"], employee["name"]))
    return {
        "department": department.strip() if department and department.strip() else "all",
        "count": len(selected),
        "employees": [
            {
                "id": employee["id"],
                "name": employee["name"],
                "email": employee["email"],
                "department": employee["department"],
                "role": employee["role"],
            }
            for employee in selected
        ],
    }


TOOLS: list[Tool] = [
    get_employee_info,
    get_organigram,
    send_invoice,
    get_employee_payroll,
    list_employees,
]
