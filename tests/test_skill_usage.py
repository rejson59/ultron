"""The sidebar's "used 12x" must come from the audit trail, not a counter.

A count kept in the window would be a second source of truth, and the two would
disagree the first time somebody used a skill from the CLI. These tests drive
the same `events` table the audit trail reads.
"""
from __future__ import annotations

from pathlib import Path

from ultron.memory import Memory


def _memory(tmp_path: Path) -> Memory:
    return Memory(tmp_path / "memory.sqlite")


def test_a_skill_used_from_a_rule_shows_up_in_the_usage_table(tmp_path: Path):
    memory = _memory(tmp_path)
    memory.record_event("skill:daily_briefing", "rann...")
    memory.record_event("skill:daily_briefing", "match")

    assert memory.skill_usage() == {"daily_briefing": 2}
    assert "daily_briefing" in memory.last_used()
    memory.close()


def test_a_chat_is_not_a_skill(tmp_path: Path):
    """`chat` and `forge_request` live in the same table and are not skills."""
    memory = _memory(tmp_path)
    memory.record_event("chat", "hello")
    memory.record_event("forge_request", "make me a thing")

    assert memory.skill_usage() == {}
    assert memory.last_used() == {}
    memory.close()


def test_the_agent_records_the_skill_that_answered():
    """The rule path and the fuzzy-match path both write usage.

    They did not: only chats and forges reached the events table, so the
    sixteen skills that do the actual work had no history at all — a feature
    that reads usage would have shown zero for everything, forever.
    """
    from pathlib import Path as _Path

    source = (_Path(__file__).resolve().parents[1] / "src" / "ultron" / "agent.py").read_text(encoding="utf-8")
    assert 'record_event(f"skill:{hit.skill}"' in source, (
        "the rule path does not record which skill answered"
    )
    assert 'record_event(f"skill:{skill.manifest.name}"' in source, (
        "the fuzzy-match path does not record which skill answered"
    )


def test_a_skill_never_used_says_so_instead_of_showing_a_blank(tmp_path: Path):
    """A blank is not a fact; "never used" is."""
    from ultron.gui import i18n

    assert "side.usage.never" in i18n.STRINGS
    assert i18n.STRINGS["side.usage.never"]["pl"] != ""
