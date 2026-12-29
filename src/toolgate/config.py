# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Load configuration from the environment and a local .env file.
# Connections: registry path, audit key and optional model provider keys.

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ENV_KEYS = (
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "TOOLGATE_DB_PATH",
    "TOOLGATE_AUDIT_HMAC_KEY",
)


def load_dotenv(path: str | Path = ".env") -> dict[str, str]:
    """Read KEY=VALUE lines. Existing environment values win. No value is logged."""
    values: dict[str, str] = {}
    env_path = Path(path)
    if not env_path.is_file():
        return values
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


@dataclass(frozen=True)
class Config:
    db_path: str = "toolgate.db"
    audit_hmac_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""

    @property
    def model_configured(self) -> bool:
        return bool(self.groq_api_key or self.openrouter_api_key)


def load_config(env_file: str | Path = ".env") -> Config:
    file_values = load_dotenv(env_file)

    def get(key: str, default: str = "") -> str:
        return os.environ.get(key) or file_values.get(key) or default

    return Config(
        db_path=get("TOOLGATE_DB_PATH", "toolgate.db"),
        audit_hmac_key=get("TOOLGATE_AUDIT_HMAC_KEY"),
        groq_api_key=get("GROQ_API_KEY"),
        openrouter_api_key=get("OPENROUTER_API_KEY"),
    )
