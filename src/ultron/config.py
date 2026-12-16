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

from .paths import project_root, ultron_home

AUTONOMY_LEVELS = ("full", "tiered", "confirm")


def _default_env_path() -> Path:
    """Where the user's ``.env`` lives: the data folder, not beside the code.

    Keys are data. The migration from the old install moved ``.env`` into
    ``ultron_home()``, and the README promises it survives reinstalling. But
    both readers and writers here pointed at ``project_root()`` — in an
    installed build that resolves inside PyInstaller's *temp* folder, so keys
    the user migrated were never found and keys the settings screen wrote were
    gone at the next start (or the next temp cleanup). The installed app could
    not be configured at all.

    The data folder wins. A source checkout keeps its repo-root ``.env``
    working as a read-only fallback, because that is where `cp .env.example
    .env` puts it. New writes always go to the data folder.
    """
    data_env = ultron_home() / ".env"
    if data_env.is_file():
        return data_env
    legacy = project_root() / ".env"
    if legacy.is_file():
        return legacy
    return data_env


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

    # ── desktop preferences ─────────────────────────────────────────────
    # What the settings screen writes on the Appearance, Tray and Updates
    # tabs. Kept here beside the rest of the user's config, in the same file,
    # because a preference that evaporates on reinstall is not a preference.
    theme_mode: str = "system"       # "system" | "light" | "dark"
    tray_enabled: bool = True
    close_to_tray: bool = True
    auto_check_updates: bool = True

    # ── constructors ────────────────────────────────────────────────────
    @classmethod
    def load(cls, env_file: Path | None = None) -> "Settings":
        """Build settings from defaults, ``.env`` (if any) and environment."""
        env_file = env_file or _default_env_path()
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
            theme_mode=get("ULTRON_THEME_MODE", "system").lower(),
            tray_enabled=get("ULTRON_TRAY_ENABLED", "1").lower() in ("1", "true", "yes", "on"),
            close_to_tray=get("ULTRON_CLOSE_TO_TRAY", "1").lower() in ("1", "true", "yes", "on"),
            auto_check_updates=get("ULTRON_AUTO_CHECK_UPDATES", "1").lower() in ("1", "true", "yes", "on"),
        )
        if settings.autonomy not in AUTONOMY_LEVELS:
            settings.autonomy = "tiered"
        if settings.theme_mode not in ("system", "light", "dark"):
            settings.theme_mode = "system"
        return settings

    # ── persistence ─────────────────────────────────────────────────────
    #: The settings the GUI can edit, and the environment name each one loads
    #: from. One table, so the screen, the writer and `load()` cannot drift.
    ENV_KEYS = {
        "autonomy": "ULTRON_AUTONOMY",
        "openai_api_key": "ULTRON_OPENAI_API_KEY",
        "openai_base_url": "ULTRON_OPENAI_BASE_URL",
        "openai_model": "ULTRON_OPENAI_MODEL",
        "openrouter_api_key": "ULTRON_OPENROUTER_API_KEY",
        "openrouter_model": "ULTRON_OPENROUTER_MODEL",
        "gemini_api_key": "ULTRON_GEMINI_API_KEY",
        "gemini_model": "ULTRON_GEMINI_MODEL",
        "anthropic_api_key": "ULTRON_ANTHROPIC_API_KEY",
        "anthropic_model": "ULTRON_ANTHROPIC_MODEL",
        "ollama_base_url": "ULTRON_OLLAMA_BASE_URL",
        "ollama_model": "ULTRON_OLLAMA_MODEL",
        "ollama_enabled": "ULTRON_OLLAMA_ENABLED",
        "theme_mode": "ULTRON_THEME_MODE",
        "tray_enabled": "ULTRON_TRAY_ENABLED",
        "close_to_tray": "ULTRON_CLOSE_TO_TRAY",
        "auto_check_updates": "ULTRON_AUTO_CHECK_UPDATES",
    }

    #: Secret fields. Written to `.env` like everything else, but never shown in
    #: a screenshot, a log or a report — and the screen masks them.
    SECRET_FIELDS = ("openai_api_key", "openrouter_api_key", "gemini_api_key",
                     "anthropic_api_key")

    def save_env(self, updates: Dict[str, str], env_file: Path | None = None) -> Path:
        """Write the given settings into ``.env``, keeping everything else.

        A settings screen whose "Save" only changed the running process would
        look like it worked and be gone at the next start. The file is rewritten
        line by line so comments, blank lines and settings this screen does not
        know about survive — it is the user's file, not ours.
        """
        # Always the data folder: a key written next to a reinstallable program
        # is a key the next reinstall throws away.
        env_file = env_file or (ultron_home() / ".env")
        wanted = {
            self.ENV_KEYS[field]: str(value)
            for field, value in updates.items()
            if field in self.ENV_KEYS
        }
        lines: List[str] = []
        if env_file.is_file():
            lines = env_file.read_text(encoding="utf-8").splitlines()

        seen = set()
        out: List[str] = []
        for line in lines:
            key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
            if key in wanted:
                out.append(f"{key}={wanted[key]}")
                seen.add(key)
            else:
                out.append(line)
        missing = [key for key in wanted if key not in seen]
        if missing:
            if out and out[-1].strip():
                out.append("")
            out.append("# Written by the settings screen")
            out.extend(f"{key}={wanted[key]}" for key in missing)

        env_file.parent.mkdir(parents=True, exist_ok=True)
        env_file.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
        # The file may hold keys; keep it to the owner.
        try:
            env_file.chmod(0o600)
        except OSError:
            pass
        return env_file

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
