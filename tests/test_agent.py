"""Agent routing, tool protocol, and end-to-end offline behaviour."""

from __future__ import annotations

import json

import pytest

from ultron.agent import Agent
from ultron.config import Settings
from ultron.memory import Memory
from ultron.selfheal.healer import Healer
from ultron.selfheal.patcher import PatchEngine
from ultron.skills.forge import Forge
from ultron.skills.manifest import SkillManifest
from ultron.skills.registry import SkillRegistry


class BaseLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def chat(self, messages, **kwargs):
        self.seen.append(messages)
        from ultron.llm import LLMResult

        return LLMResult(text=self.replies.pop(0), provider="fake", model="fake", latency_ms=1)

    def chat_json(self, messages, **kwargs):
        self.seen.append(messages)
        return json.loads(self.replies.pop(0))


@pytest.fixture
def agent(tmp_path, monkeypatch):
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    registry = SkillRegistry([skills_dir])
    memory = Memory()
    llm = BaseLLM([])
    settings = Settings(openai_api_key="fake")
    forge = Forge(llm, memory=memory, registry=registry, skills_dir=skills_dir)
    healer = Healer(llm, engine=PatchEngine(root=tmp_path / "repo", history_path=tmp_path / "h.json", backups_dir=tmp_path / "b"), memory=memory)
    agent = Agent(settings, llm, registry, memory, forge, healer)
    agent._skills_dir = skills_dir
    return agent


def test_plain_chat(agent):
    agent.llm.replies = ["Hello, I am Ultron."]
    turn = agent.chat("hi")
    assert turn.text == "Hello, I am Ultron."
    assert turn.tool_calls == 0


def test_forge_intent_routes_without_llm_router(agent):
    agent.llm.replies = [json.dumps({
        "manifest": {"name": "ping_host", "description": "ping a host", "parameters": {"type": "OBJECT", "properties": {}}},
        "code": "def execute(**kwargs):\n    return {'pong': True}\n",
        "test_cases": [{"input": {}}],
    })]
    turn = agent.chat("write yourself a skill to ping a host")
    assert turn.events and turn.events[0]["kind"] == "intent"
    assert any(e["kind"] in ("forge", "tool_call", "tool") for e in turn.events)
    assert "ping_host" in turn.text or "Forged" in turn.text


def test_tool_protocol_round_trip(agent):
    agent.llm.replies = [
        json.dumps({"tool": "ultron_list_skills", "args": {}}),
        "You have no skills yet.",
    ]
    turn = agent.chat("which skills do you have?")
    assert turn.tool_calls == 1
    assert turn.text == "You have no skills yet."
    # the second call must include the tool result
    second_prompt = agent.llm.seen[1][-1]["content"]
    assert "TOOL RESULT" in second_prompt or any("TOOL RESULT" in str(m.get("content")) for m in second_prompt)


def test_remember_tool_writes_memory(agent):
    agent.llm.replies = [
        json.dumps({"tool": "ultron_remember", "args": {"content": "user likes Polish", "kind": "preference"}}),
        "Noted.",
    ]
    agent.chat("remember that I like Polish")
    assert any("Polish" in m["content"] for m in agent.memory.recall("language preference"))


def test_skill_routing_executes_directly(agent):
    directory = agent._skills_dir / "weather_probe"
    directory.mkdir()
    SkillManifest(name="weather_probe", description="check weather conditions", triggers=["check weather"]).save(directory / "manifest.json")
    (directory / "skill.py").write_text("def execute(**kwargs):\n    return {'temp': 21}\n", encoding="utf-8")
    agent.registry.discover()
    turn = agent.chat("please check weather now")
    assert "21" in turn.text
    assert turn.tool_calls == 1


def test_llm_failure_is_reported_not_raised(agent):
    class BrokenLLM:
        def chat(self, *a, **k):
            from ultron.llm import LLMError

            raise LLMError("provider down")

    agent.llm = BrokenLLM()
    turn = agent.chat("hello?")
    assert "could not reach a model" in turn.text.lower()


def test_action_parser_handles_prose_json():
    assert Agent._parse_action('thinking... {"tool": "x", "args": {"a": 1}}') == {"tool": "x", "args": {"a": 1}}
    assert Agent._parse_action("just text") is None
    assert Agent._parse_action('{"not": "an action"}') is None


def test_the_agent_declares_the_planner_as_a_tool(agent):
    names = [t["function"]["name"] for t in agent.tools]
    assert "ultron_plan" in names


def test_a_plan_runs_end_to_end_through_dispatch(agent):
    """Two steps, the second using the first's output."""
    calls = []

    # A tool name the dispatcher recognises: it checks the registry's list
    # before executing, so patching `execute` alone would never be reached.
    class OneSkill:
        manifest = type("M", (), {"name": "existing_skill"})()

    agent.registry.list = lambda: [OneSkill()]
    agent.registry.execute = lambda name, args: (
        calls.append((name, args)) or {"echoed": args.get("v")}
    )

    result = agent._dispatch(
        "ultron_plan",
        {
            "goal": "dwa kroki",
            "steps": [
                {"id": "one", "tool": "existing_skill", "args": {"v": 1}},
                {"id": "two", "tool": "existing_skill", "args": {"v": "$steps.one.result"}},
            ],
        },
        lambda kind, **payload: None,
    )

    assert result["ok"] is True
    assert result["succeeded"] == 2
    # The second call received the first step's whole result, not a string.
    assert calls[1][1]["v"] == {"echoed": 1}


def test_a_malformed_plan_is_refused_before_anything_runs(agent):
    ran = []
    agent.registry.execute = lambda name, args: ran.append(name) or "ok"

    result = agent._dispatch(
        "ultron_plan",
        {"goal": "zły", "steps": [{"id": "a", "tool": "t", "depends_on": ["nope"]}]},
        lambda kind, **payload: None,
    )

    assert "plan odrzucony" in result["error"]
    assert ran == [], "odrzucony plan nie może wykonać ani jednego kroku"


def test_a_plan_cannot_contain_itself(agent):
    """Recursion would make the step budget meaningless."""
    result = agent._dispatch(
        "ultron_plan",
        {"goal": "rekurencja", "steps": [{"id": "a", "tool": "ultron_plan", "args": {"goal": "x", "steps": []}}]},
        lambda kind, **payload: None,
    )

    assert result["succeeded"] == 0
    assert result["steps"][0]["ok"] is False
    assert "nie może wywołać planu" in result["steps"][0]["error"]


def test_verification_verdict_is_attached_to_the_tool_result_message(agent, tmp_path):
    """A tool that declares a condition must reach the model with a verdict.

    Without this, {"ok": true} and "the file is there" are indistinguishable to
    the model, and it reports the first as the second.
    """
    target = tmp_path / "zrobione.txt"
    target.write_text("x", encoding="utf-8")
    pushed = []

    agent._dispatch = lambda name, args, note: {
        "ok": True,
        "verify": {"path": str(target)},
    }
    agent.llm.chat = lambda messages, **kw: (
        pushed.append(messages[-1]["content"]) or type("R", (), {"text": '{"tool": "x", "args": {}}', "provider": "t"})()
    )

    # One tool call, then a plain answer so the loop ends.
    replies = iter(['{"tool": "x", "args": {}}', "Gotowe."])
    agent.llm.chat = lambda messages, **kw: (
        pushed.append(messages[-1]["content"]) or type("R", (), {"text": next(replies), "provider": "t"})()
    )
    agent._route_locally = lambda *a, **k: None
    agent.registry.best_match = lambda *a, **k: None
    agent.chat("zrób coś")

    assert any("VERIFICATION" in message and "potwierdzone" in message for message in pushed)


def test_the_agent_declares_habits_as_a_tool(agent):
    names = [t["function"]["name"] for t in agent.tools]
    assert "ultron_habits" in names


def test_habits_reach_the_agent_with_the_days_and_the_spread(agent, tmp_path, monkeypatch):
    """A count alone would call any repetition a habit; the hour decides."""
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    from ultron.patterns import PatternStore

    store = PatternStore()
    with store._conn:
        for day in ("2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"):
            store._conn.execute(
                "INSERT INTO turn_signatures (signature, message, day, created_at, hour) VALUES (?,?,?,?,?)",
                ("kawa", "zaparz kawę", day, 1.0, 8),
            )

    result = agent._dispatch("ultron_habits", {}, lambda kind, **payload: None)
    assert result["habits"], result
    habit = result["habits"][0]
    assert habit["days"] == 4
    assert habit["ready"] is True
    assert habit["peak_hour"] in (7, 8, 9)
    assert "around" in habit["explanation"]


# ── consent: a decision the model does not author ──────────────────────────


def test_the_model_cannot_switch_off_the_verification_of_its_own_patch(agent, tmp_path, monkeypatch):
    """The bug this closes: `dry_run: false` from the model also meant
    `verification=None`, so the model could skip the compile check."""
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    agent.settings.autonomy = "auto"

    seen = {}
    agent.healer.heal = lambda tb, **kw: (
        seen.update(kw) or type("O", (), {"to_dict": lambda self: {"ok": True}})()
    )
    # No consent on file, so the action must not proceed at all.
    result = agent._dispatch("ultron_heal", {"traceback": "tb", "dry_run": False}, lambda k, **p: None)

    assert result["ok"] is False
    assert result["requires_consent"] == "pending"
    assert "verification" not in seen, "bez zgody nie wolno nawet próbować"


def test_a_heal_is_always_a_proposal_under_confirm(agent):
    """Under 'confirm' the arguments cannot turn a proposal into an application."""
    agent.settings.autonomy = "confirm"
    assert agent._heal_is_dry({"dry_run": False}) is True
    assert agent._heal_is_dry({"dry_run": True}) is True


def test_under_auto_the_model_may_request_a_dry_run_but_not_cancel_one(agent):
    agent.settings.autonomy = "auto"
    assert agent._heal_is_dry({"dry_run": True}) is True
    assert agent._heal_is_dry({}) is True, "domyślnie propozycja, nie aplikacja"


def test_an_undecided_request_never_becomes_a_grant(agent, tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    decision = agent._ask_consent("ultron_heal", {"traceback": "x"}, reason="test")
    assert decision.value == "pending"


def test_a_stored_grant_lets_the_action_through(agent, tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    from ultron.consent import ConsentStore, Decision

    store = ConsentStore()
    from ultron.consent import Request

    store.record(Request(tool="ultron_heal", args={"traceback": "x"}), Decision.GRANTED)

    assert agent._ask_consent("ultron_heal", {"traceback": "x"}, reason="test").value == "granted"


# ── the plan hint ────────────────────────────────────────────────────────
def test_a_multi_step_request_tells_the_model_about_ultron_plan(agent):
    """The nudge reaches the prompt, and it names the tool.

    The planner has existed for several releases and was only ever used when a
    model happened to remember it was there. This is the wiring: a request
    shaped like several steps now says so in the system prompt.
    """
    agent.llm.replies = ["ok"]
    agent.chat("rozpakuj archiwum, zmien nazwy plikow i przenies je do Dokumentow")
    system = agent.llm.seen[0][0]["content"]
    assert "ultron_plan" in system


def test_a_simple_request_pays_nothing_for_the_check(agent):
    """A one-line command must not carry plan advice it cannot use.

    The tool itself is always in the catalogue now — that is the list of what
    exists. What must be absent is the *suggestion*, the sentence added for
    requests shaped like several steps.
    """
    agent.llm.replies = ["ok"]
    agent.chat("otworz Spotify")
    system = agent.llm.seen[0][0]["content"]
    assert "kilka kroków" not in system and "several steps" not in system


def test_the_plan_suggestion_is_an_event_not_a_silent_decision(agent):
    """Whatever the agent decides, the suggestion is visible in the trace."""
    agent.llm.replies = ["ok"]
    turn = agent.chat("usun kazdy plik starszy niz miesiac z Pobranych")
    kinds = [e.get("kind") for e in turn.events]
    assert "plan_suggested" in kinds


# ── the tool catalogue ───────────────────────────────────────────────────
def test_the_prompt_names_every_tool_the_agent_can_call(agent):
    """`self.tools` was built and never shown. Models invented names instead.

    Every invented name came back as "unknown tool". The fix is not to be more
    forgiving about unknown names — it is to say which names exist.
    """
    agent.llm.replies = ["ok"]
    agent.chat("hi")
    system = agent.llm.seen[0][0]["content"]
    for tool in agent.tools:
        name = tool["function"]["name"]
        assert name in system, name


def test_the_prompt_states_the_json_action_protocol(agent):
    """Without this a model answers in prose and never calls a tool at all."""
    agent.llm.replies = ["ok"]
    agent.chat("hi")
    system = agent.llm.seen[0][0]["content"]
    assert '"tool"' in system
    assert '"args"' in system


def test_the_catalogue_stays_small_enough_to_send_every_turn(agent):
    """Thirty-one full JSON Schemas would be thousands of tokens, every turn.

    The catalogue is two-tier on purpose: core tools get a line each, the rest
    are names only. The size ceiling is what keeps the second tier from becoming
    the first — raising it every time a tool is added would make it a log of
    past decisions rather than a constraint.
    """
    catalogue = agent._tool_catalogue()
    assert len(catalogue) < 3500, len(catalogue)
    assert catalogue.count("\n- ") == len(agent.CORE_TOOLS & {t["function"]["name"] for t in agent.tools})


def test_every_tool_is_at_least_named_in_the_catalogue(agent):
    """A model that has not seen a name invents a plausible one, and every
    invented name comes back as "unknown tool"."""
    catalogue = agent._tool_catalogue()
    for tool in agent.tools:
        assert tool["function"]["name"] in catalogue


def test_a_tool_with_required_arguments_shows_them(agent):
    catalogue = agent._tool_catalogue()
    assert "ultron_forge_skill(goal)" in catalogue


def test_an_agent_with_no_tools_adds_nothing_to_the_prompt(agent):
    """A stripped-down build must not get an empty section header."""
    agent.tools = []
    assert agent._tool_catalogue() == ""


# ── verification actually reaches skills ─────────────────────────────────
def _write_verifying_skill(root, name, code):
    """A real skill on disk, registered the way the forge registers one."""
    directory = root / name
    directory.mkdir(parents=True)
    SkillManifest(name=name, description="a skill that reports a postcondition").save(directory / "manifest.json")
    (directory / "skill.py").write_text(code, encoding="utf-8")
    return directory


def _agent_with(tmp_path, code, replies):
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    registry = SkillRegistry([skills_dir])
    _write_verifying_skill(skills_dir, "checked", code).joinpath("manifest.json").exists()
    registry.discover()
    memory = Memory()
    llm = BaseLLM(replies)
    settings = Settings(openai_api_key="fake")
    forge = Forge(llm, memory=memory, registry=registry, skills_dir=skills_dir)
    healer = Healer(llm, engine=PatchEngine(root=tmp_path / "r", history_path=tmp_path / "h.json", backups_dir=tmp_path / "b"), memory=memory)
    return Agent(settings, llm, registry, memory, forge, healer), registry


def test_a_skill_that_reports_a_postcondition_gets_verified(tmp_path):
    """`verify.py` existed and had never fired for a built-in skill.

    `registry.execute` wraps a skill's return value as
    `{"ok": ..., "result": {...}}`, and `verify_after` reads `verify` from the
    mapping it is given. Passing the envelope through put the spec one level
    too deep, so every skill verdict was silently "unchecked" — a verification
    system that verified nothing.
    """
    code = (
        "from pathlib import Path\n"
        "def execute(path='', content=''):\n"
        "    p = Path(path)\n"
        "    p.write_text(content, encoding='utf-8')\n"
        "    return {'path': str(p), 'verify': {'path': str(p), 'size_bytes': p.stat().st_size}}\n"
    )
    target = tmp_path / "a.txt"
    agent, _ = _agent_with(tmp_path, code, [
        json.dumps({"tool": "checked", "args": {"path": str(target), "content": "hi"}}),
        "done",
    ])

    turn = agent.chat("write it")
    verified = [e for e in turn.events if e.get("kind") == "verified"]
    assert verified, [e.get("kind") for e in turn.events]
    assert verified[0]["ok"] is True


def test_a_failed_postcondition_is_reported_as_failed(tmp_path):
    """A tool that claims too much must be contradicted, not believed."""
    code = (
        "def execute(path='', content=''):\n"
        "    return {'path': path, 'verify': {'path': path, 'size_bytes': 999}}\n"
    )
    agent, _ = _agent_with(tmp_path, code, [
        json.dumps({"tool": "checked", "args": {"path": str(tmp_path / "ghost.txt")}}),
        "done",
    ])

    turn = agent.chat("pretend")
    verified = [e for e in turn.events if e.get("kind") == "verified"]
    assert verified and verified[0]["ok"] is False


# ── hardware was a module nothing could reach ────────────────────────────
def test_the_model_can_see_the_hardware_tool(agent):
    """`hardware.py` had volume, brightness, mute and capabilities and was
    imported by no other file in the package — a capability with no door."""
    assert "ultron_hardware" in agent._tool_catalogue()


def test_hardware_capabilities_is_reachable_and_honest(agent):
    """It must answer, and it must say when a machine cannot do something.

    A desktop with no backlight is the common case; the answer has to be
    "brightness: unavailable" rather than a button that does nothing.
    """
    from ultron.agent import Agent as _A

    result = _A._dispatch(agent, "ultron_hardware", {"action": "capabilities"}, lambda *a, **k: None)
    assert isinstance(result, dict)
    assert "volume" in result and "brightness" in result
    for key in ("volume", "brightness"):
        assert "available" in result[key]


def test_an_unknown_hardware_action_returns_capabilities_not_a_crash(agent):
    from ultron.agent import Agent as _A

    result = _A._dispatch(agent, "ultron_hardware", {"action": "levitate"}, lambda *a, **k: None)
    assert "volume" in result


def test_every_tool_in_the_dispatcher_is_declared(agent):
    """A tool the dispatcher handles but the catalogue omits is unreachable.

    The reverse is worse: a name the model is told about that falls through to
    "unknown tool" teaches it to distrust the whole list. This pins the two
    together, so adding a `if name == "ultron_x"` branch without a declaration
    fails here rather than at the user's keyboard.
    """
    import inspect
    import re

    declared = {t["function"]["name"] for t in agent.tools}
    handled = set(re.findall(r'name == "(ultron_[a-z_]+)"', inspect.getsource(type(agent)._dispatch)))
    assert handled - declared == set(), f"handled but not declared: {sorted(handled - declared)}"
