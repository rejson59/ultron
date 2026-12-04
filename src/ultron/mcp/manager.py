"""MCP manager: one process per configured server, lazily started, pooled.

Ultron ships with MCP support for arbitrary servers (filesystem, git,
fetch, sqlite, playwright, spotify, …). Three safety properties matter:

1. **Command allowlist.** A config file is data; data must not be able to run
   arbitrary binaries as the user. Only executables from an allowlist may be
   spawned (`npx`, `node`, `uvx`, `python`, `deno`, `bun`, `docker` by default),
   extendable explicitly via ``allowed_commands``.
2. **Per-server enable flag.** Every server is off until the user turns it on.
   Disabled servers are never spawned.
3. **Ids, not names.** Tools are exposed as ``server__tool`` so that two
   servers may define the same tool name without shadowing each other.

The manager is process-wide and thread-safe; the HTTP API and the agent share
one instance.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..re.mcp_client import MCPClient, MCPError, REAUnavailable

logger = logging.getLogger("ultron.mcp.manager")

DEFAULT_ALLOWED_COMMANDS = ("npx", "node", "uvx", "python", "python3", "deno", "bun", "docker", "rea")


@dataclass
class MCPServerConfig:
    name: str
    command: str
    args: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    enabled: bool = False
    description: str = ""

    @property
    def argv(self) -> str:
        parts = [self.command, *self.args]
        return " ".join(parts)

    def executable(self) -> str:
        """Bare program name, with Windows launcher suffixes removed.

        ``C:\\Python311\\python.exe`` and ``python`` must validate against the
        same allowlist entry; requiring the extension to be spelled out would
        make the allowlist unusable on Windows.
        """
        # Split on both separators: a Windows path in a config file must
        # validate the same way whether it is inspected on Windows or on a
        # machine that only reads the file (Path() is platform-bound).
        name = re.split(r"[\\/]", self.command)[-1].lower()
        for suffix in (".exe", ".cmd", ".bat", ".com"):
            if name.endswith(suffix):
                return name[: -len(suffix)]
        return name


@dataclass
class MCPToolDescriptor:
    qualified_name: str
    server: str
    tool: str
    description: str
    input_schema: Dict[str, Any]

    def as_openai_function(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.qualified_name,
                "description": f"[MCP:{self.server}] {self.description}",
                "parameters": self.input_schema or {"type": "OBJECT", "properties": {}},
            },
        }


class MCPManager:
    def __init__(self, config_path: Optional[Path] = None, allowed_commands: Optional[List[str]] = None):
        from ..paths import ultron_home

        self.config_path = Path(config_path) if config_path else ultron_home() / "mcp_servers.json"
        self.allowed = [c.lower() for c in (allowed_commands or DEFAULT_ALLOWED_COMMANDS)]
        self._servers: Dict[str, MCPServerConfig] = {}
        self._clients: Dict[str, MCPClient] = {}
        self._tools: Dict[str, MCPToolDescriptor] = {}
        self._lock = threading.RLock()
        self.load()

    # ── configuration ───────────────────────────────────────────────────
    def load(self) -> List[MCPServerConfig]:
        with self._lock:
            self._servers = {}
            if not self.config_path.is_file():
                return []
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                logger.warning("mcp_servers.json is invalid: %s", exc)
                return []
            entries = data.get("servers", data if isinstance(data, list) else [])
            for entry in entries:
                if not isinstance(entry, dict) or not entry.get("name"):
                    continue
                config = MCPServerConfig(
                    name=str(entry["name"]),
                    command=str(entry.get("command", "")),
                    args=[str(a) for a in entry.get("args", [])],
                    env={str(k): str(v) for k, v in (entry.get("env") or {}).items()},
                    enabled=bool(entry.get("enabled", False)),
                    description=str(entry.get("description", "")),
                )
                ok, reason = self.validate(config)
                if not ok:
                    logger.warning("MCP server %s not loaded: %s", config.name, reason)
                    continue
                self._servers[config.name] = config
            return list(self._servers.values())

    def save(self) -> None:
        with self._lock:
            payload = {
                "servers": [
                    {
                        "name": s.name,
                        "command": s.command,
                        "args": s.args,
                        "env": s.env,
                        "enabled": s.enabled,
                        "description": s.description,
                    }
                    for s in self._servers.values()
                ]
            }
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def validate(self, config: MCPServerConfig) -> tuple[bool, str]:
        if not config.command:
            return False, "no command"
        executable = config.executable()
        if executable not in self.allowed:
            return False, f"command '{executable}' is not in the MCP allowlist {self.allowed}"
        if not shutil.which(config.command) and not config.command.startswith((".", "/")):
            return False, f"'{config.command}' is not on PATH"
        return True, ""

    def add(self, config: MCPServerConfig) -> tuple[bool, str]:
        ok, reason = self.validate(config)
        if not ok:
            return False, reason
        with self._lock:
            self._servers[config.name] = config
        self.save()
        return True, "saved"

    def set_enabled(self, name: str, enabled: bool) -> bool:
        with self._lock:
            if name not in self._servers:
                return False
            self._servers[name].enabled = enabled
        if not enabled:
            self.stop(name)
        self.save()
        return True

    def servers(self) -> List[Dict[str, Any]]:
        with self._lock:
            out = []
            for config in self._servers.values():
                client = self._clients.get(config.name)
                out.append(
                    {
                        "name": config.name,
                        "command": config.argv,
                        "enabled": config.enabled,
                        "description": config.description,
                        "running": bool(client and client.is_alive()),
                        "tools": [t.tool for t in self._tools.values() if t.server == config.name],
                    }
                )
            return out

    # ── runtime ─────────────────────────────────────────────────────────
    def client(self, name: str) -> MCPClient:
        with self._lock:
            config = self._servers.get(name)
            if not config:
                raise MCPError(f"Unknown MCP server {name!r}")
            if not config.enabled:
                raise MCPError(f"MCP server {name!r} is disabled; enable it in mcp_servers.json")
            client = self._clients.get(name)
            if client and client.is_alive():
                return client
            client = MCPClient(" ".join([config.command, *config.args]), env=config.env, timeout=300, start_timeout=180)
            try:
                client.start()
            except REAUnavailable as exc:
                raise MCPError(f"MCP server {name!r} failed to start: {exc}") from exc
            self._clients[name] = client
            for tool in client.tools:
                descriptor = MCPToolDescriptor(
                    qualified_name=f"{name}__{tool.name}",
                    server=name,
                    tool=tool.name,
                    description=tool.description,
                    input_schema=tool.input_schema,
                )
                self._tools[descriptor.qualified_name] = descriptor
            return client

    def stop(self, name: Optional[str] = None) -> None:
        with self._lock:
            names = [name] if name else list(self._clients)
            for server in names:
                client = self._clients.pop(server, None)
                if client:
                    client.stop()
                for key in [k for k, v in self._tools.items() if v.server == server]:
                    self._tools.pop(key, None)

    def stop_all(self) -> None:
        self.stop(None)

    def refresh_tools(self) -> List[MCPToolDescriptor]:
        """Start every enabled server and merge their tool catalogues."""
        errors: List[str] = []
        with self._lock:
            enabled = [s for s in self._servers.values() if s.enabled]
        for config in enabled:
            try:
                self.client(config.name)
            except MCPError as exc:
                errors.append(f"{config.name}: {exc}")
        if errors:
            logger.warning("MCP refresh issues: %s", "; ".join(errors))
        with self._lock:
            return list(self._tools.values())

    def tool_declarations(self) -> List[Dict[str, Any]]:
        return [t.as_openai_function() for t in self._tools.values()]

    def call(self, qualified_name: str, arguments: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, Any]:
        with self._lock:
            descriptor = self._tools.get(qualified_name)
        if not descriptor:
            raise MCPError(f"Unknown MCP tool {qualified_name!r}")
        client = self.client(descriptor.server)
        return client.call_tool(descriptor.tool, arguments or {}, timeout=timeout)
