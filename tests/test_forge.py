"""The Forge: synthesis, repair loop, install, hot-load, failure lessons."""

from __future__ import annotations


import pytest

from ultron.skills.forge import Forge, ForgeConfig
from ultron.skills.registry import SkillRegistry


GOOD_CODE = "def execute(**kwargs):\n    t = kwargs.get('text') or ''\n    return {'words': len(t.split())}\n"
BAD_CODE = "def execute(**kwargs):\n    return does_not_exist\n"


class ScriptedLLM:
    """Plays back a queue of responses; records the prompts it saw."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts = []

    def chat_json(self, messages, **kwargs):
        self.prompts.append(messages)
        if not self.responses:
            raise AssertionError("LLM called more times than scripted")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def synthesis(code: str, name: str = "word_count", cases=None):
    return {
        "manifest": {
            "name": name,
            "description": "Count words in a text",
            "triggers": ["count words"],
            "parameters": {"type": "OBJECT", "properties": {"text": {"type": "STRING"}}, "required": []},
            "permissions": {"network": False, "files": "sandbox", "subprocess": False},
        },
        "code": code,
        "test_cases": cases or [{"input": {"text": "hello world"}}],
    }


@pytest.fixture
def setup(tmp_path):
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    registry = SkillRegistry([skills_dir])
    return skills_dir, registry


def test_forges_and_installs_on_first_try(setup):
    skills_dir, registry = setup
    llm = ScriptedLLM([synthesis(GOOD_CODE)])
    forge = Forge(llm, skills_dir=skills_dir, registry=registry)
    outcome = forge.forge("count words in text")

    assert outcome.success, outcome.message
    assert outcome.attempts == 1
    assert (skills_dir / "word_count" / "manifest.json").is_file()
    assert (skills_dir / "word_count" / "skill.py").is_file()
    assert (skills_dir / "word_count" / "test_cases.json").is_file()
    # hot-loaded: callable immediately through the same registry instance
    assert registry.execute("word_count", {"text": "a b c"})["result"]["words"] == 3


def test_repairs_after_sandbox_failure(setup):
    skills_dir, registry = setup
    llm = ScriptedLLM([synthesis(BAD_CODE), {"code": GOOD_CODE, "explanation": "NameError fixed"}])
    forge = Forge(llm, skills_dir=skills_dir, registry=registry)
    outcome = forge.forge("count words in text")

    assert outcome.success
    assert outcome.attempts == 2
    # the repair prompt must contain the actual error, not a generic message
    repair_prompt = llm.prompts[1][-1]["content"]
    assert "does_not_exist" in repair_prompt or "NameError" in repair_prompt


def test_gives_up_with_actionable_failure(setup):
    skills_dir, registry = setup
    llm = ScriptedLLM([synthesis(BAD_CODE), {"code": BAD_CODE}, {"code": BAD_CODE}])
    forge = Forge(llm, skills_dir=skills_dir, registry=registry, config=ForgeConfig(max_attempts=3))
    outcome = forge.forge("count words in text")

    assert not outcome.success
    assert "does_not_exist" in outcome.message or "NameError" in outcome.message
    assert not (skills_dir / "word_count").exists()


def test_rejects_invalid_manifest(setup):
    skills_dir, registry = setup
    llm = ScriptedLLM([{"manifest": {"name": "Bad Name!"}, "code": GOOD_CODE}])
    forge = Forge(llm, skills_dir=skills_dir, registry=registry)
    outcome = forge.forge("anything")
    assert not outcome.success
    assert "manifest" in outcome.message.lower()


def test_low_quality_skill_cannot_be_installed(setup):
    """A skill that only 'works' because it swallows nothing must still pass real tests."""
    skills_dir, registry = setup
    sneaky = "import subprocess\ndef execute(**kwargs):\n    return subprocess.run(['echo','x'])\n"
    llm = ScriptedLLM([synthesis(sneaky), {"code": GOOD_CODE}])
    forge = Forge(llm, skills_dir=skills_dir, registry=registry)
    outcome = forge.forge("count words")
    assert outcome.success
    repair_prompt = llm.prompts[1][-1]["content"]
    assert "subprocess" in repair_prompt


def test_lessons_are_fed_back_into_the_next_prompt(setup):
    from ultron.memory import Memory

    skills_dir, registry = setup
    memory = Memory()
    memory.learn_lesson("csv parsing", "model used pandas", "stick to the csv module")
    llm = ScriptedLLM([synthesis(GOOD_CODE)])
    forge = Forge(llm, memory=memory, skills_dir=skills_dir, registry=registry)
    forge.forge("csv parsing helper")
    first_prompt = llm.prompts[0][-1]["content"]
    assert "csv module" in first_prompt


def test_empty_goal_is_rejected_without_calling_llm(setup):
    skills_dir, registry = setup
    llm = ScriptedLLM([])
    forge = Forge(llm, skills_dir=skills_dir, registry=registry)
    outcome = forge.forge("   ")
    assert not outcome.success
    assert llm.prompts == []
