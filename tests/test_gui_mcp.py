"""MCP in the window: the difference between configured and available.

The manager, the client and the recipes all worked — from the CLI. The window
built its agent without a manager, and `Agent.tool_declarations()` only adds MCP
tools when it has one, so a server added with `ultron mcp add` worked in a
terminal and did not exist in the GUI. Two front ends to one program disagreeing
about what the program can do is worse than either being wrong.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "src" / "ultron" / "gui"


def test_the_window_hands_the_agent_an_mcp_manager():
    """`Agent(...)` then `agent.mcp = ...` — without this the tools vanish."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    assert "MCPManager()" in source, (
        "the window does not build an MCP manager, so no MCP tool reaches the model"
    )
    assert re.search(r"self\.agent\.mcp\s*=\s*self\.mcp", source), (
        "the manager is built but never given to the agent"
    )


def test_the_window_does_not_start_mcp_servers_while_it_is_being_built():
    """`refresh_tools()` starts every enabled server, each with a 180-second
    start timeout, on the thread that builds the window.

    A server entry that points at something slow therefore delayed the window by
    up to three minutes per server, with no window on screen to say why. The
    tools may arrive late; they may not hold up the app.
    """
    source = (GUI / "app.py").read_text(encoding="utf-8")
    match = re.search(r"self\.mcp = MCPManager\(\)(.*?)\n        self\.history", source, re.S)
    assert match, "the MCP setup block is gone"
    block = match.group(1)
    # Match the *call*, not the word: a comment explaining why it is not called
    # is not a call, and a test that cannot tell them apart is a test that will
    # refuse the explanation.
    assert not re.search(r"^\s*(self\.)?mcp\.refresh_tools\(", block, re.M), (
        "refresh_tools() runs inside __init__; a slow server blocks the window"
    )
    assert "QTimer.singleShot(400, self._start_mcp)" in source, (
        "nothing schedules the MCP start after the window is up"
    )
    start = re.search(r"def _start_mcp\(self\)(.*?)\n    def ", source, re.S)
    assert start, "_start_mcp is gone"
    assert "BackgroundTask" in start.group(1), (
        "the servers are started on the GUI thread and freeze it while they answer"
    )


def test_a_broken_server_entry_does_not_stop_the_window_from_opening():
    """A malformed `mcp_servers.json` must cost a log line, not a traceback."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    block = re.search(r"def _on_mcp_failed\(self, message: str\)(.*?)\n    def ", source, re.S)
    assert block, "_on_mcp_failed is gone"
    assert "self._mcp_ready = False" in block.group(1)


def test_the_settings_dialog_lists_the_servers_and_lets_one_be_switched_off():
    source = (GUI / "widgets.py").read_text(encoding="utf-8")
    assert "self._mcp.servers()" in source, "settings never asks the manager anything"
    assert "QCheckBox(server" in source, "no control to enable or disable a server"
    assert "self._mcp.set_enabled(" in source, "the checkbox is drawn but never written back"


def test_saving_the_keys_still_happens_when_a_server_refuses_to_save():
    """The two writes are independent on purpose: an unwritable mcp.json must not
    lose the API keys the user just typed."""
    source = (GUI / "widgets.py").read_text(encoding="utf-8")
    match = re.search(r"def _save\(self\) -> None:(.*?)\n    def ", source, re.S)
    assert match, "_save is gone"
    body = match.group(1)
    save_env_at = body.index("save_env")
    mcp_at = body.index("_save_mcp")
    assert save_env_at < mcp_at, (
        "MCP is saved before .env, so a failure there would skip the keys"
    )


def test_the_tool_list_really_grows_when_a_manager_is_present():
    """The claim this whole file is about, checked against the real agent.

    A manager that reports one tool must make `agent.tools` one entry longer.
    If that stops being true, the wiring above is decoration.
    """
    from ultron.config import Settings
    from ultron.llm import LLMClient
    from ultron.memory import Memory
    from ultron.paths import builtin_skills_dir, user_skills_dir
    from ultron.selfheal.healer import Healer
    from ultron.skills.forge import Forge
    from ultron.skills.registry import SkillRegistry

    from ultron.agent import Agent

    class FakeMCP:
        def tool_declarations(self):
            return [{"type": "function", "function": {"name": "fake_mcp_tool", "parameters": {}}}]

        @property
        def tools(self):
            return [{"type": "function", "function": {"name": "fake_mcp_tool", "parameters": {}}}]

        def refresh_tools(self):
            return []

        def servers(self):
            return []

    settings = Settings.load()
    llm = LLMClient(settings)
    registry = SkillRegistry([builtin_skills_dir(), user_skills_dir()])
    registry.discover()
    memory = Memory()
    forge = Forge(llm, memory=memory, registry=registry)
    healer = Healer(llm, memory=memory, settings=settings)

    without = Agent(settings, llm, registry, memory, forge, healer)
    count_without = len(without.tools)

    with_mcp = Agent(settings, llm, registry, memory, forge, healer, mcp_manager=FakeMCP())
    names = [d["function"]["name"] for d in with_mcp.tools]

    assert "fake_mcp_tool" in names, "an MCP tool never reaches the tool list"
    assert len(names) == count_without + 1, (
        f"the list went from {count_without} to {len(names)} — expected exactly one more"
    )
