"""RE layer: playbook rendering and MCP framing against a real fake server."""

from __future__ import annotations

import sys

import pytest

from ultron.re.mcp_client import MCPClient, MCPError, REAUnavailable
from ultron.re.playbook import InvestigationBrief, build_investigation_prompt, render_playbook

FAKE_SERVER = r'''
import json, sys

TOOLS = [
    {"name": "analyze_javascript_application", "description": "Analyze a JS app",
     "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}}}},
    {"name": "inspect_artifact", "description": "Inspect an artifact",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}}},
]

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"serverInfo": {"name": "fake-rea", "version": "1.0"}, "capabilities": {}}}))
    elif method == "notifications/initialized":
        pass
    elif method == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}))
    elif method == "tools/call":
        params = msg.get("params", {})
        name = params.get("name")
        args = params.get("arguments", {})
        if name == "analyze_javascript_application":
            text = "modules=3 ipc_boundaries=2 target=" + str(args.get("target"))
            print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": False}}))
        elif name == "inspect_artifact":
            print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "magic=EX5 build=4210"}], "isError": False}}))
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "no such tool"}}))
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown method"}}))
    sys.stdout.flush()
'''


class TestPlaybook:
    def test_playbook_has_all_phases(self):
        text = render_playbook()
        for phase in ("Phase 0 — Frame", "Phase 1 — Map", "Phase 2 — Trace", "Phase 3 — Evidence ledger", "Phase 4 — Reconstruct", "Phase 5 — Verify", "Phase 6 — Report"):
            assert phase in text

    def test_brief_renders_constraints(self):
        brief = InvestigationBrief(target="myapp.exe", question="how does licensing work?")
        rendered = brief.render()
        assert "myapp.exe" in rendered
        assert "authorised" in rendered

    def test_prompt_includes_tools_and_brief(self):
        prompt = build_investigation_prompt(
            InvestigationBrief(target="bundle.asar", question="how is search implemented?"),
            ["analyze_javascript_application"],
        )
        assert "analyze_javascript_application" in prompt
        assert "bundle.asar" in prompt
        assert "Do not speculate" in prompt


class TestMCPClient:
    @pytest.fixture
    def client(self, tmp_path):
        server = tmp_path / "fake_server.py"
        server.write_text(FAKE_SERVER, encoding="utf-8")
        client = MCPClient(f"{sys.executable} {server}", timeout=15, start_timeout=10)
        yield client
        client.stop()

    def test_handshake_and_tools(self, client):
        client.start()
        assert client.is_alive()
        assert client.server_info["serverInfo"]["name"] == "fake-rea"
        assert [t.name for t in client.tools] == ["analyze_javascript_application", "inspect_artifact"]

    def test_call_tool(self, client):
        client.start()
        result = client.call_tool("analyze_javascript_application", {"target": "/tmp/app"})
        assert result["ok"] is True
        assert "modules=3" in result["text"]

    def test_unknown_tool_is_rejected_locally(self, client):
        client.start()
        with pytest.raises(MCPError, match="no tool named"):
            client.call_tool("rm_rf", {})

    def test_missing_executable_is_clear(self):
        client = MCPClient("definitely-not-a-binary-xyz")
        with pytest.raises(REAUnavailable, match="not on PATH"):
            client.start()

    def test_timeout_on_dead_server(self, tmp_path):
        silent = tmp_path / "silent.py"
        silent.write_text("import time\nwhile True: time.sleep(60)\n", encoding="utf-8")
        client = MCPClient(f"{sys.executable} {silent}", timeout=1, start_timeout=1)
        with pytest.raises(REAUnavailable, match="timed out"):
            client.start()
        client.stop()


def test_resolve_command_survives_windows_backslashes(monkeypatch):
    """shlex with posix=True treats \ as an escape and mangles Windows paths.

    The resolved argv must contain the executable that ``which`` returned,
    never a backslash-stripped version of it.
    """
    import os as _os

    from ultron.re.mcp_client import MCPClient

    target = r"C:\hostedtoolcache\windows\Python\3.11.9\x64\python.exe"
    monkeypatch.setattr("shutil.which", lambda name: target)
    monkeypatch.setattr(_os, "name", "nt")
    argv = MCPClient.resolve_command(f'"{target}" C:\\tmp\\server.py')
    assert argv[0] == target
    assert argv[1] == r"C:\tmp\server.py"
