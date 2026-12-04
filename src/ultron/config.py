"""Settings: layered resolution from defaults → .env → os.environ.

Ultron intentionally depends on nothing beyond ``pyyaml``/``httpx`` at the
core level. A tiny hand-rolled dotenv parser keeps the install surface small
and makes settings easy to audit.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List

from .paths import project_root

AUTONOMY_LEVELS = ("full", "tiered", "confirm")


def _parse_dotenv(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'\"")
        if key:
            values[key] = value
    return values


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


@dataclass
class Settings:
    """Runtime configuration for one Ultron instance."""

    autonomy: str = "full"
    provider_order: List[str] = field(
        default_factory=lambda: ["openai", "openrouter", "gemini", "anthropic", "ollama"]
    )

    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4.1"

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "anthropic/claude-sonnet-4.5"

    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_model: str = "gemini-2.5-flash"

    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    anthropic_model: str = "claude-sonnet-4-5"

    ollama_base_url: str = "http://127.0.0.1:11434/v1"
    ollama_model: str = "qwen2.5-coder:14b"
    ollama_enabled: bool = False

    rea_command: str = "npx -y rea-agents@latest"
    request_timeout_s: float = 120.0
    max_retries: int = 2

    # ── constructors ────────────────────────────────────────────────────
    @classmethod
    def load(cls, env_file: Path | None = None) -> "Settings":
        """Build settings from defaults, ``.env`` (if any) and environment."""
        env_file = env_file or (project_root() / ".env")
        dotenv = _parse_dotenv(env_file)

        def get(key: str, default: str) -> str:
            return os.environ.get(key, dotenv.get(key, default)).strip()

        def get_float(key: str, default: float) -> float:
            try:
                return float(get(key, str(default)))
            except ValueError:
                return default

        def get_int(key: str, default: int) -> int:
            try:
                return int(get(key, str(default)))
            except ValueError:
                return default

        settings = cls(
            autonomy=get("ULTRON_AUTONOMY", "full").lower(),
            provider_order=[p.strip() for p in get("ULTRON_PROVIDER_ORDER", "openai,openrouter,gemini,anthropic,ollama").split(",") if p.strip()],
            openai_api_key=get("ULTRON_OPENAI_API_KEY", ""),
            openai_base_url=get("ULTRON_OPENAI_BASE_URL", "https://api.openai.com/v1"),
            openai_model=get("ULTRON_OPENAI_MODEL", "gpt-4.1"),
            openrouter_api_key=get("ULTRON_OPENROUTER_API_KEY", ""),
            openrouter_base_url=get("ULTRON_OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
            openrouter_model=get("ULTRON_OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5"),
            gemini_api_key=get("ULTRON_GEMINI_API_KEY", ""),
            gemini_base_url=get("ULTRON_GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"),
            gemini_model=get("ULTRON_GEMINI_MODEL", "gemini-2.5-flash"),
            anthropic_api_key=get("ULTRON_ANTHROPIC_API_KEY", ""),
            anthropic_base_url=get("ULTRON_ANTHROPIC_BASE_URL", "https://api.anthropic.com/v1"),
            anthropic_model=get("ULTRON_ANTHROPIC_MODEL", "claude-sonnet-4-5"),
            ollama_base_url=get("ULTRON_OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"),
            ollama_model=get("ULTRON_OLLAMA_MODEL", "qwen2.5-coder:14b"),
            ollama_enabled=get("ULTRON_OLLAMA_ENABLED", "0").lower() in ("1", "true", "yes", "on"),
            rea_command=get("ULTRON_REA_COMMAND", "npx -y rea-agents@latest"),
            request_timeout_s=get_float("ULTRON_REQUEST_TIMEOUT_S", 120.0),
            max_retries=get_int("ULTRON_MAX_RETRIES", 2),
        )
        if settings.autonomy not in AUTONOMY_LEVELS:
            settings.autonomy = "tiered"
        return settings

    # ── introspection ───────────────────────────────────────────────────
    def available_providers(self) -> List[str]:
        """Providers that are plausibly usable right now."""
        available: List[str] = []
        for name in self.provider_order:
            if name == "ollama":
                if self.ollama_enabled:
                    available.append(name)
                continue
            if name in ("openai", "openrouter", "gemini", "anthropic") and not getattr(self, f"{name}_api_key"):
                continue
            available.append(name)
        return available

    def redacted(self) -> Dict[str, Any]:
        """A settings view safe to print or log."""
        out: Dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if "api_key" in f.name and value:
                out[f.name] = value[:4] + "…" + value[-2:]
            else:
                out[f.name] = value
        return out
