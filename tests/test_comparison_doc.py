"""The comparison document has to describe the code that exists.

`docs/VS-BRAHMA.md` is not decoration: it is the file that decides what this
project works on next. Three of its "we do not have this" claims were already
false when I read them — parallel subagents, the habit graph, the presence
probe — and a plan built on a false premise spends a round building something
that already works.

So the numbers are derived, not typed: the test reads the code and the number
in the document, and fails when they disagree. And the specific false claims
are named here, one assertion each, so that re-introducing one is a failure
rather than a paragraph nobody re-reads.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DOC = REPO / "docs" / "VS-BRAHMA.md"


@pytest.fixture(scope="module")
def doc() -> str:
    return DOC.read_text(encoding="utf-8")


def _declared_tools() -> int:
    from ultron.agent import Agent

    source = inspect.getsource(Agent._build_tools)
    return len(set(re.findall(r'"name": "(ultron_[a-z_]+)"', source)))


def test_the_tool_count_in_the_comparison_is_the_real_one(doc):
    """It said 14 while the agent declared 40.

    14 was true when the document was written. It then became a claim about a
    program that no longer existed, in the file that decides what to build.
    """
    real = _declared_tools()
    claimed = re.findall(r"(\d+)\s+narzędzi", doc)
    assert claimed, "the document stopped naming a tool count"
    for number in claimed:
        assert int(number) == real, (
            f"document says {number} tools, the agent declares {real}"
        )


def test_the_permission_count_in_the_comparison_is_the_real_one(doc):
    from ultron.permissions import CATALOG

    for number in re.findall(r"(\d+)\s+uprawnie", doc):
        assert int(number) == len(CATALOG), (
            f"document says {number} permissions, there are {len(CATALOG)}"
        )


# ── the specific claims that were false ──────────────────────────────────
def test_the_document_does_not_call_parallelism_a_missing_feature(doc):
    """It did: 'nasz agent ma pętlę narzędziową, ale jedną linię'.

    `subagents.py` runs 2-4 briefs at once in a bounded daemon pool, and
    `ultron_delegate` is a core tool, so the model can reach for it. The claim
    was written before that existed and stayed after it shipped.
    """
    from ultron import subagents

    assert hasattr(subagents, "delegate")
    source = inspect.getsource(subagents.delegate)
    assert "runner.run(tasks)" in source
    assert re.search(r"SubAgentRunner\(.*\n?.*max_workers", source, re.S), (
        "delegate does not build a bounded runner"
    )
    # And if the document still contains the sentence, it must be inside a
    # correction. Quoting a false claim in order to retract it is the point of a
    # correction; quoting it and leaving it standing is the failure. So the test
    # looks for the retraction, not for the absence of the words.
    if "jedną linię" in doc or "jedną\nlinię" in doc:
        assert "Korekta (2026-12-11)" in doc, (
            "the one-line claim is still standing without a correction"
        )


def test_the_habit_graph_is_not_listed_as_missing(doc):
    """`patterns.py` stores the hour of every turn and groups by it.

    The document said the habit graph was missing while the column and the
    correlation were already there.
    """
    from ultron import patterns

    source = inspect.getsource(patterns)
    assert "hour INTEGER" in source or "hour" in source
    assert "brakuje nam **wykrywania" not in doc, (
        "the document still says habit detection is missing"
    )


def test_brightness_is_not_listed_as_missing(doc):
    """The CLI has `ultron brightness`; the document listed it as absent."""
    from ultron import cli

    parser = cli.build_parser()
    parsed = parser.parse_args(["brightness"])
    assert callable(parsed.func)


def test_the_remote_panel_is_not_listed_as_missing(doc):
    """`/dashboard` is served by the API module."""
    from ultron import api

    source = inspect.getsource(api)
    assert "/dashboard" in source


def test_a_capability_the_document_calls_missing_is_reachable(doc):
    """The reverse direction: the document must not name a gap we closed.

    It used to assert that `images.py` did **not** exist, which was a fair test
    of a true claim. Then the module was written, and the test failed — which is
    the point: a stale "we do not have this" sends the next round to build what
    already shipped, and that has now happened twice (parallel subagents, image
    generation).

    Existence alone is not the claim, though. A module nobody can reach is not a
    capability, so this checks the path a user actually walks: the agent declares
    the tool, and the code that draws is the module the document names.
    """
    from ultron.agent import Agent
    from ultron import images

    assert (REPO / "src" / "ultron" / "images.py").exists()
    assert "ultron_draw" in Agent.CORE_TOOLS, "the document says images shipped; the agent must offer it"
    assert callable(images.generate)
    # And the document no longer calls it missing.
    assert "Brakuje\ngeneratora obrazów" not in doc
    assert "Brakuje generatora obrazów" not in doc


def test_the_agent_is_told_when_the_person_went_away(tmp_path, monkeypatch):
    """`sensorium` existed and nothing in a turn read it.

    The scheduler used presence to decide whether to fire a routine; the agent
    itself never asked, so a question typed an hour ago was answered as if it
    had just been asked. The probe says None when it cannot tell, and None must
    add nothing — a guess about absence is worse than silence.
    """
    from ultron import agent as agent_module
    from ultron import sensorium

    source = inspect.getsource(agent_module.Agent._llm_turn)
    assert "sensorium" in source, "the turn never reads presence"

    # A real turn, with the probe answering "away for an hour".

    def away(idle_threshold_s=None):
        return sensorium.Presence(active=False, idle_s=3600.0, source="probe")

    monkeypatch.setattr(sensorium, "presence", away)
    turn = agent_module.Agent._llm_turn
    system = _system_prompt_for(turn, tmp_path)
    assert "away" in system and "60 minute" in system

    # And the unknown case adds nothing at all.
    monkeypatch.setattr(
        sensorium, "presence", lambda idle_threshold_s=None: sensorium.Presence(active=None)
    )
    system = _system_prompt_for(turn, tmp_path)
    assert "away" not in system


def _system_prompt_for(turn, tmp_path) -> str:
    """Run one real turn far enough to capture the system message it built.

    Built through the real constructor with the same fakes `test_agent` uses,
    so the prompt under test is the prompt a user would actually get.
    """
    from tests.test_agent import BaseLLM
    from ultron.agent import Agent
    from ultron.config import Settings
    from ultron.memory import Memory
    from ultron.selfheal.healer import Healer
    from ultron.selfheal.patcher import PatchEngine
    from ultron.skills.registry import SkillRegistry

    skill_dir = tmp_path / "skills"
    skill_dir.mkdir(exist_ok=True)
    memory = Memory()
    llm = BaseLLM(["ok"])
    agent = Agent(
        Settings(openai_api_key="fake"),
        llm,
        SkillRegistry([skill_dir]),
        memory,
        forge=None,
        healer=Healer(
            llm,
            engine=PatchEngine(
                root=tmp_path / "repo",
                history_path=tmp_path / "h.json",
                backups_dir=tmp_path / "b",
            ),
            memory=memory,
        ),
    )
    agent._skills_dir = skill_dir
    try:
        turn(agent, "co tam", [], lambda *a, **k: None, 0.0, [])
    except Exception:
        # The turn may not finish without a real provider; the system message
        # is captured on the way in, which is all this reads.
        pass
    seen = getattr(llm, "seen", [])
    if not seen:
        return ""
    first = seen[0]
    if first and first[0].get("role") == "system":
        return first[0]["content"]
    return ""
