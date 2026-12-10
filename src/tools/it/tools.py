"""IT support tools.

The reboot tool is intentionally a simulation: an email assistant must never
restart a real computer without explicit confirmation, and this project has no
device-management integration.
"""

from __future__ import annotations

import os
import platform
import shutil
from datetime import datetime, timezone
from typing import Any

from ...base import Tool, ToolError, tool

_UPDATE_GUIDES: dict[str, dict[str, Any]] = {
    "windows": {
        "label": "Windows",
        "steps": [
            "Save your work and plug the computer into power.",
            "Open Start > Settings > Windows Update.",
            "Select 'Check for updates' and install every available update.",
            "Restart when prompted and check again until no updates remain.",
        ],
    },
    "macos": {
        "label": "macOS",
        "steps": [
            "Save your work, plug the computer into power and back up important files.",
            "Open System Settings > General > Software Update.",
            "Select 'Update Now' for available updates.",
            "Restart when prompted and check again until no updates remain.",
        ],
    },
    "linux": {
        "label": "Linux",
        "steps": [
            "Save your work and back up important files.",
            "Debian/Ubuntu: run 'sudo apt update && sudo apt upgrade'.",
            "Fedora: run 'sudo dnf upgrade --refresh'. Arch: run 'sudo pacman -Syu'.",
            "Restart after kernel or core library updates.",
        ],
    },
}

_UPDATE_NOTES = [
    "Keep the computer connected to power during the update.",
    "Save open documents before restarting.",
    "If an update keeps failing, contact IT support with the error message.",
]


def _normalise_os(value: str) -> str:
    text = value.strip().lower()
    if "win" in text:
        return "windows"
    if "mac" in text or "darwin" in text or "os x" in text or "osx" in text:
        return "macos"
    if "linux" in text or "ubuntu" in text or "debian" in text or "fedora" in text:
        return "linux"
    raise ToolError(
        f"Unsupported operating system '{value}'. "
        "Supported values are Windows, macOS and Linux."
    )


def _detected_os() -> str:
    system = platform.system().lower()
    if "darwin" in system:
        return "macos"
    if "windows" in system:
        return "windows"
    if "linux" in system:
        return "linux"
    raise ToolError(
        f"Could not detect a supported operating system (found '{platform.system()}'). "
        "Pass operating_system explicitly."
    )


@tool(
    namespace="it",
    description=(
        "Get the operating system version, architecture and hostname of the "
        "user's computer. Use this to identify the device before troubleshooting."
    ),
)
def get_system_version() -> dict[str, Any]:
    """Return basic operating system and host information."""
    return {
        "hostname": platform.node() or "unknown",
        "operating_system": platform.system() or "unknown",
        "os_release": platform.release() or "unknown",
        "os_version": platform.version() or "unknown",
        "architecture": platform.machine() or "unknown",
        "python_version": platform.python_version(),
    }


@tool(
    namespace="it",
    description=(
        "Report the computer's current state: CPU count and load average, disk "
        "usage and an overall health status (healthy, warning or critical)."
    ),
)
def get_system_state() -> dict[str, Any]:
    """Return a lightweight health snapshot of the machine."""
    cpu_count = os.cpu_count() or 1
    disk = shutil.disk_usage("/")
    disk_percent = round(disk.used / disk.total * 100, 1)

    try:
        load_1, load_5, load_15 = os.getloadavg()
    except (AttributeError, OSError):
        load_average = None
    else:
        load_average = {
            "1m": round(load_1, 2),
            "5m": round(load_5, 2),
            "15m": round(load_15, 2),
        }

    warnings: list[str] = []
    critical = disk_percent >= 95
    warning = 85 <= disk_percent < 95

    if disk_percent >= 95:
        warnings.append(f"Disk is almost full ({disk_percent}% used).")
    elif disk_percent >= 85:
        warnings.append(f"Disk usage is high ({disk_percent}% used).")

    if load_average is not None:
        one_minute = load_average["1m"]
        if one_minute > cpu_count * 2:
            critical = True
            warnings.append(
                f"CPU load is critically high ({one_minute} for {cpu_count} cores)."
            )
        elif one_minute > cpu_count:
            warning = True
            warnings.append(
                f"CPU load is elevated ({one_minute} for {cpu_count} cores)."
            )

    if not warnings:
        warnings.append("No issues detected.")

    status = "critical" if critical else "warning" if warning else "healthy"

    return {
        "hostname": platform.node() or "unknown",
        "platform": f"{platform.system()} {platform.release()}".strip(),
        "status": status,
        "cpu": {"count": cpu_count, "load_average": load_average},
        "disk": {
            "total_gb": round(disk.total / 1024**3, 1),
            "used_gb": round(disk.used / 1024**3, 1),
            "free_gb": round(disk.free / 1024**3, 1),
            "percent_used": disk_percent,
        },
        "warnings": warnings,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


@tool(
    namespace="it",
    description=(
        "Restart the user's computer. This is a simulation that never reboots "
        "the real machine. Call it first without confirm to check that a reboot "
        "is required; only call it with confirm=true after the user has agreed "
        "and saved their work."
    ),
    parameter_descriptions={
        "confirm": "Must be true to schedule the simulated reboot.",
        "delay_seconds": "Grace period before restarting, in seconds (0-3600).",
    },
)
def reboot_pc(confirm: bool = False, delay_seconds: int = 60) -> dict[str, Any]:
    """Simulate rebooting the computer."""
    if delay_seconds < 0:
        raise ToolError("delay_seconds cannot be negative.")
    if delay_seconds > 3600:
        raise ToolError("delay_seconds cannot exceed 3600.")

    if not confirm:
        return {
            "scheduled": False,
            "simulated": True,
            "requires_confirmation": True,
            "message": (
                "Reboot not scheduled. Ask the user to save their work, then "
                "call reboot_pc with confirm=true."
            ),
        }

    return {
        "scheduled": True,
        "simulated": True,
        "delay_seconds": delay_seconds,
        "message": (
            f"The computer would reboot in {delay_seconds} seconds. "
            "This is a mock: nothing was actually rebooted."
        ),
    }


@tool(
    namespace="it",
    description=(
        "Get step-by-step instructions for updating the computer's operating "
        "system. Use this for questions such as 'how do I update my PC?'."
    ),
    parameter_descriptions={
        "operating_system": (
            "Optional operating system, e.g. 'Windows 11', 'macOS' or 'Linux'. "
            "Detected automatically when omitted."
        )
    },
)
def get_update_instructions(
    operating_system: str | None = None,
) -> dict[str, Any]:
    """Return operating-system update instructions."""
    system = (
        _normalise_os(operating_system)
        if operating_system and operating_system.strip()
        else _detected_os()
    )
    guide = _UPDATE_GUIDES[system]
    return {
        "operating_system": guide["label"],
        "steps": list(guide["steps"]),
        "notes": list(_UPDATE_NOTES),
    }


TOOLS: list[Tool] = [
    get_system_version,
    get_system_state,
    reboot_pc,
    get_update_instructions,
]
