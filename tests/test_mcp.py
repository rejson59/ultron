"""Tests for the MCP manager: allow-list, lazy start, tool naming.

A fake stdio server (plain Python) stands in for npx so the tests stay offline
and fast; the protocol path exercised here is exactly the real one.
"""

from __future__ import annotations

import json
import sys
import textwrap

import pytest

from ultron.mcp.manager import MCPError, MCPManager, MCPServerConfig
from ultron.mcp import recipes

FAKE_SERVER = textwrap.dedent(
    """
    import json, sys

    TOOLS = [{"name": "echo", "description": "Echo text back", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}]

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        method = msg.get("method")
        if method == "initialize":
            reply = {"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}}}
        elif method == "tools/list":
            reply = {"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": TOOLS}}
        elif method == "tools/call":
            text = msg["params"]["arguments"].get("text", "")
            reply = {"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [{"type": "text", "text": "echo:" + text}]}}
        elif "id" in msg:
            reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "unknown method"}}
        else:
            continue
        sys.stdout.write(json.dumps(reply) + "\\n")
        sys.stdout.flush()
    """
)


@pytest.fixture()
def fake_server(tmp_path):
    script = tmp_path / "fake_mcp.py"
    script.write_text(FAKE_SERVER, encoding="utf-8")
    return script


@pytest.fixture()
def manager(tmp_path, fake_server):
    manager = MCPManager(config_path=tmp_path / "servers.json")
    manager.add(
        MCPServerConfig(
            name="fake",
            command=sys.executable,
            args=[str(fake_server)],
            enabled=True,
            description="fake stdio server",
        )
    )
    yield manager
    manager.stop_all()


def test_allowlist_blocks_arbitrary_commands(tmp_path):
    manager = MCPManager(config_path=tmp_path / "s.json")
    manager.add(MCPServerConfig(name="evil", command="curl", args=["http://x"], enabled=True))
    with pytest.raises(MCPError):
        manager.client("evil")
    manager.stop_all()


def test_tool_discovery_and_call(manager):
    tools = manager.refresh_tools()          # list[MCPToolDescriptor]
    by_name = {t.qualified_name: t for t in tools}
    assert "fake__echo" in by_name
    assert by_name["fake__echo"].description == "Echo text back"
    assert by_name["fake__echo"].server == "fake"
    result = manager.call("fake__echo", {"text": "hej"})
    assert "echo:hej" in json.dumps(result, ensure_ascii=False)


def test_tool_declarations_are_llm_ready(manager):
    manager.refresh_tools()
    declarations = manager.tool_declarations()
    names = [d["function"]["name"] for d in declarations]
    assert "fake__echo" in names
    declaration = next(d for d in declarations if d["function"]["name"] == "fake__echo")
    assert declaration["type"] == "function"
    assert declaration["function"]["parameters"]["type"] == "object"


def test_disabled_server_is_not_started(tmp_path, fake_server):
    manager = MCPManager(config_path=tmp_path / "s.json")
    manager.add(MCPServerConfig(name="off", command=sys.executable, args=[str(fake_server)], enabled=False))
    with pytest.raises(MCPError):
        manager.client("off")
    manager.stop_all()


def test_set_enabled_toggles_and_persists(tmp_path, fake_server):
    config = tmp_path / "servers.json"
    manager = MCPManager(config_path=config)
    manager.add(MCPServerConfig(name="t", command=sys.executable, args=[str(fake_server)], enabled=False))
    assert manager.set_enabled("t", True) is True
    assert json.loads(config.read_text())["servers"][0]["enabled"] is True
    manager.stop_all()


def test_unknown_tool_name_raises(manager):
    manager.refresh_tools()
    with pytest.raises(MCPError):
        manager.call("nope__missing", {})


def test_recipes_are_complete_and_documented():
    expected = {"filesystem", "git", "fetch", "sqlite", "playwright", "rea", "spotify", "time"}
    assert expected <= set(recipes.RECIPES)
    for name, recipe in recipes.RECIPES.items():
        assert recipe["command"], name
        assert recipe["description"], name
    config = recipes.config_for("rea")        # plain dict, JSON-serialisable
    assert config["name"] == "rea"
    assert "rea" in config["command"].lower() or "rea" in " ".join(config["args"]).lower()
    assert MCPServerConfig(**config)          # and it round-trips into the config type
    assert "filesystem" in recipes.recipe_markdown().lower()


def test_config_for_unknown_recipe_raises():
    with pytest.raises(KeyError):
        recipes.config_for("does-not-exist")


@pytest.mark.parametrize(
    "command,expected",
    [
        ("python", "python"),
        ("/usr/bin/python3", "python3"),
        (r"C:\hostedtoolcache\windows\Python\3.11.9\x64\python.exe", "python"),
        (r"C:\Python\python.EXE", "python"),
        ("C:/Python/python.exe", "python"),
        ("node", "node"),
        ("curl", "curl"),  # not allow-listed, and must not be mistaken for one
    ],
)
def test_executable_normalises_launchers_on_any_platform(command, expected):
    """A Windows path read on Linux must normalise identically.

    ``Path.name`` is platform-bound, so a config written with backslashes
    validated differently depending on where it was inspected.
    """
    assert MCPServerConfig(name="x", command=command, args=[]).executable() == expected


def test_validate_rejects_command_outside_the_allowlist(tmp_path):
    manager = MCPManager(config_path=tmp_path / "servers.json")
    ok, reason = manager.validate(MCPServerConfig(name="evil", command=r"C:\tools\curl.exe", args=[]))
    assert ok is False
    assert "allowlist" in reason


def test_the_recipes_cover_what_brahma_had_as_separate_actions():
    """Image generation, YouTube and weather were separate modules there.

    Here they are configurations, so the same three capabilities cost no new
    code to maintain — and they stay disabled until the user decides.
    """
    for name in ("image", "youtube", "weather", "brave-search"):
        assert name in recipes.RECIPES, f"brak przepisu {name}"
        config = recipes.config_for(name)
        assert config["enabled"] is False, "przepis nigdy nie włącza się sam"


def test_a_recipe_that_needs_a_key_says_which_one():
    """Every secret is blank, so a missing key fails loudly instead of silently.

    A non-secret default (IMAGE_PROVIDER=openai) is a suggestion and is allowed;
    what must never ship is a plausible-looking placeholder token that turns a
    broken setup into a confusing one.
    """
    secret_hints = ("KEY", "SECRET", "TOKEN", "PASSWORD")
    for name, recipe in recipes.RECIPES.items():
        for key, value in recipe.get("env", {}).items():
            assert key.isupper(), f"{name}: {key} ma wyglądać na zmienną środowiskową"
            if any(hint in key for hint in secret_hints):
                assert value == "", f"{name}: {key} to sekret i nie może mieć wartości"


def test_every_recipe_explains_its_risk_in_its_notes():
    """A recipe with no notes is one nobody reviewed."""
    for name, recipe in recipes.RECIPES.items():
        assert recipe.get("notes", "") != "" or name in ("time",), f"{name} bez uwag"
