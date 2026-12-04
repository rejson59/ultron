"""A small, dependency-free MCP (Model Context Protocol) stdio client.

Implemented against the JSON-RPC 2.0 framing MCP servers use on stdio:
newline-delimited JSON, one message per line. Used here to talk to the REA
reverse-engineering server (``npx -y rea-agents@latest``), but it is generic
enough for any MCP server that speaks the same transport.

Safety properties:
- the server is spawned with a minimal, explicitly built environment;
- responses are size-capped so a hostile target cannot exhaust memory;
- every request has a deadline and is cleaned up on shutdown;
- stderr is drained continuously so the child can never block on a full pipe.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import shlex
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("ultron.mcp")

DEFAULT_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
PROTOCOL_VERSION = "2024-11-05"


class MCPError(RuntimeError):
    """Protocol or transport failure talking to an MCP server."""


class REAUnavailable(MCPError):
    """The REA server could not be started on this machine."""


@dataclass
class MCPTool:
    name: str
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=dict)


class MCPClient:
    def __init__(
        self,
        command: str,
        *,
        timeout: float = 120.0,
        start_timeout: float = 60.0,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        cwd: Optional[Path] = None,
        env: Optional[Dict[str, str]] = None,
    ):
        self.command = command
        self.timeout = timeout
        self.start_timeout = start_timeout
        self.max_response_bytes = max_response_bytes
        self.cwd = cwd
        self.extra_env = env or {}
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._next_id = 0
        self._responses: Dict[int, "queue.Queue[dict]"] = {}
        self._reader: Optional[threading.Thread] = None
        self._stderr_reader: Optional[threading.Thread] = None
        self._stderr_tail: List[str] = []
        self._server_info: Dict[str, Any] = {}
        self._tools: List[MCPTool] = []

    # ── lifecycle ───────────────────────────────────────────────────────
    @staticmethod
    def resolve_command(command: str) -> List[str]:
        # posix=True treats backslash as an escape, which silently mangles
        # "C:\\Python311\\python.exe" into "C:Python311python.exe". Never do
        # that on Windows — the command is already a plain argv string there.
        parts = shlex.split(command, posix=(os.name != "nt"))
        if not parts:
            raise REAUnavailable("empty MCP command")
        executable = shutil.which(parts[0])
        if not executable:
            raise REAUnavailable(
                f"'{parts[0]}' is not on PATH. REA needs Node.js/npm to run "
                f"(npx -y rea-agents@latest). Install Node 20+ and retry."
            )
        return [executable, *parts[1:]]

    def _environment(self) -> Dict[str, str]:
        keep = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env.setdefault("NO_COLOR", "1")
        env["REA_MCP_MAX_RESPONSE_BYTES"] = str(self.max_response_bytes)
        env.update(self.extra_env)
        return env

    def start(self) -> bool:
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return True
            argv = self.resolve_command(self.command)
            logger.info("starting MCP server: %s", " ".join(argv))
            try:
                self._proc = subprocess.Popen(
                    argv,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    env=self._environment(),
                    cwd=str(self.cwd) if self.cwd else None,
                )
            except OSError as exc:
                raise REAUnavailable(f"could not spawn MCP server: {exc}") from exc

            self._reader = threading.Thread(target=self._read_loop, name="mcp-reader", daemon=True)
            self._reader.start()
            self._stderr_reader = threading.Thread(target=self._drain_stderr, name="mcp-stderr", daemon=True)
            self._stderr_reader.start()

            try:
                result = self._request("initialize", {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"roots": {"listChanged": False}},
                    "clientInfo": {"name": "ultron", "version": "0.1.0"},
                }, timeout=self.start_timeout)
                self._server_info = result or {}
                self._notify("notifications/initialized", {})
                self.refresh_tools()
                return True
            except MCPError as exc:
                stderr_hint = " | ".join(self._stderr_tail[-6:])
                self.stop()
                raise REAUnavailable(
                    f"MCP handshake failed: {exc}" + (f"\nserver stderr: {stderr_hint}" if stderr_hint else "")
                ) from exc

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            try:
                proc.stdin and proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def is_alive(self) -> bool:
        return bool(self._proc and self._proc.poll() is None)

    def __enter__(self) -> "MCPClient":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # ── protocol ────────────────────────────────────────────────────────
    def _read_loop(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        while True:
            line = proc.stdout.readline()
            if not line:
                break
            if len(line) > self.max_response_bytes:
                logger.warning("MCP response line exceeded cap (%d bytes); dropping", len(line))
                continue
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                logger.debug("non-JSON on MCP stdout: %s", line[:200])
                continue
            msg_id = message.get("id")
            if msg_id is not None and msg_id in self._responses:
                self._responses[msg_id].put(message)
            elif "method" in message:
                # server-initiated notification (logging, progress) — ignore quietly
                logger.debug("MCP notification: %s", message.get("method"))
        # pipe closed: wake everyone
        with self._lock:
            for q in self._responses.values():
                q.put({"error": {"code": -32000, "message": "MCP server closed the stream"}})

    def _drain_stderr(self) -> None:
        proc = self._proc
        if not proc or not proc.stderr:
            return
        for line in proc.stderr:
            self._stderr_tail.append(line.rstrip())
            self._stderr_tail = self._stderr_tail[-80:]

    def _write(self, payload: Dict[str, Any]) -> None:
        proc = self._proc
        if not proc or proc.poll() is not None or not proc.stdin:
            raise MCPError("MCP server is not running: " + " | ".join(self._stderr_tail[-5:]))
        data = json.dumps(payload, ensure_ascii=False)
        with self._send_lock:
            proc.stdin.write(data + "\n")
            proc.stdin.flush()

    def _notify(self, method: str, params: Dict[str, Any]) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None) -> Any:
        with self._lock:
            self._next_id += 1
            req_id = self._next_id
            inbox: "queue.Queue[dict]" = queue.Queue(maxsize=1)
            self._responses[req_id] = inbox
        try:
            self._write({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
            try:
                response = inbox.get(timeout=timeout or self.timeout)
            except queue.Empty:
                raise MCPError(f"MCP request '{method}' timed out after {timeout or self.timeout}s")
        finally:
            with self._lock:
                self._responses.pop(req_id, None)
        if "error" in response and response["error"]:
            err = response["error"]
            raise MCPError(f"MCP error {err.get('code')}: {err.get('message')}")
        return response.get("result")

    # ── high level ──────────────────────────────────────────────────────
    def refresh_tools(self) -> List[MCPTool]:
        result = self._request("tools/list", {}) or {}
        self._tools = [
            MCPTool(
                name=t.get("name", ""),
                description=t.get("description", ""),
                input_schema=t.get("inputSchema", {}) or {},
            )
            for t in result.get("tools", [])
            if t.get("name")
        ]
        logger.info("MCP server exposes %d tool(s): %s", len(self._tools), [t.name for t in self._tools][:12])
        return self._tools

    @property
    def tools(self) -> List[MCPTool]:
        return list(self._tools)

    @property
    def server_info(self) -> Dict[str, Any]:
        return dict(self._server_info)

    def call_tool(self, name: str, arguments: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, Any]:
        """Call a tool and normalise the content blocks into text."""
        if self._tools and name not in {t.name for t in self._tools}:
            raise MCPError(f"MCP server has no tool named {name!r}; available: {[t.name for t in self._tools][:20]}")
        result = self._request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout) or {}
        texts: List[str] = []
        for block in result.get("content", []) or []:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    texts.append(block.get("text", ""))
                elif block.get("type") == "resource":
                    texts.append(json.dumps(block.get("resource", {}))[: self.max_response_bytes])
        return {
            "ok": not result.get("isError", False),
            "text": "\n".join(texts),
            "structured": result.get("structuredContent"),
            "raw": result,
        }


class REASession:
    """Convenience wrapper: a lazily started REA MCP server."""

    def __init__(self, command: str = "npx -y rea-agents@latest", cwd: Optional[Path] = None):
        self.client = MCPClient(command, cwd=cwd, timeout=180.0, start_timeout=90.0)

    def ensure(self) -> MCPClient:
        if not self.client.is_alive():
            self.client.start()
        return self.client

    def close(self) -> None:
        self.client.stop()

    def analyze(self, target: str, question: str = "", **extra: Any) -> Dict[str, Any]:
        """Best-effort analysis: pick the most relevant tool the server exposes."""
        client = self.ensure()
        names = [t.name for t in client.tools]
        preferred = []
        if "analyze_javascript_application" in names:
            preferred.append("analyze_javascript_application")
        if "inspect_artifact" in names:
            preferred.append("inspect_artifact")
        candidates = preferred + [n for n in names if n.startswith(("analyze", "inspect", "extract"))]
        if not candidates:
            return {"ok": False, "error": "REA exposes no analysis tools", "tools": names}
        tool = candidates[0]
        args = {"target": target} if "target" in (client.tools[0].input_schema.get("properties") or {}) else {"path": target}
        if question:
            args["question"] = question
        args.update({k: v for k, v in extra.items() if v is not None})
        return client.call_tool(tool, args)
