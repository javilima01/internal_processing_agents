"""HR domain tools (native LangChain tools)."""

from .tools import (
    TOOLS,
    get_employee_info,
    get_employee_payroll,
    get_organigram,
    list_employees,
    send_invoice,
)

__all__ = [
    "TOOLS",
    "get_employee_info",
    "get_employee_payroll",
    "get_organigram",
    "list_employees",
    "send_invoice",
]
