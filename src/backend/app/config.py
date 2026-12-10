"""Application configuration.

The backend is intentionally configured by environment variables so it can be
deployed without changing code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_AGENTS_DIR = Path(__file__).resolve().parents[2] / "agents"


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime settings for the backend."""

    agents_dir: Path
    app_name: str = "5uai agent backend"
    app_version: str = "0.1.0"

    @classmethod
    def from_env(cls) -> Settings:
        """Build settings from environment variables.

        ``AGENTS_DIR`` may be absolute or relative to the current working
        directory. By default it points at ``src/agents`` in this repository.
        """
        raw_agents_dir = os.getenv("AGENTS_DIR")
        agents_dir = (
            Path(raw_agents_dir).expanduser() if raw_agents_dir else DEFAULT_AGENTS_DIR
        )
        return cls(agents_dir=agents_dir.resolve())
