"""Memory, learned rules and lessons."""

from __future__ import annotations

from ultron.memory import Memory


def test_remember_and_recall():
    with Memory() as memory:
        memory.remember("The user's timezone is Europe/Warsaw", kind="preference")
        memory.remember("Project Helios uses PostgreSQL 16", kind="project")
        results = memory.recall("what database does helios use")
        assert results
        assert "PostgreSQL" in results[0]["content"]


def test_recall_increments_access_count():
    with Memory() as memory:
        memory.remember("machine learning notes")
        memory.recall("machine learning")
        memory.recall("machine learning")
        results = memory.recall("machine learning")
        assert results[0]["access_count"] >= 2


def test_rules_are_deduplicated_and_injectable():
    with Memory() as memory:
        first = memory.add_rule("Always reply in Polish")
        second = memory.add_rule("always reply in polish")
        assert first["success"] and second["success"]
        assert len(memory.rules()) == 1
        context = memory.build_context("hello")
        assert "Always reply in Polish" in context


def test_rules_can_be_deactivated():
    with Memory() as memory:
        rule = memory.add_rule("Be terse")
        assert memory.deactivate_rule(rule["id"]) is True
        assert memory.rules() == []
        assert len(memory.rules(active_only=False)) == 1


def test_lessons_are_surfaced_by_topic():
    with Memory() as memory:
        memory.learn_lesson("pdf generation", "used reportlab incorrectly", "use fpdf2 with explicit page size")
        lessons = memory.relevant_lessons("generate a pdf report")
        assert lessons
        assert "fpdf2" in lessons[0]["lesson"]


def test_habits_need_frequency():
    with Memory() as memory:
        memory.record_event("morning", "open email")
        memory.record_event("morning", "open email")
        assert memory.habit_suggestion("morning", min_frequency=3) is None
        memory.record_event("morning", "open email")
        assert "open email" in (memory.habit_suggestion("morning", min_frequency=3) or "")


def test_forget():
    with Memory() as memory:
        mem = memory.remember("temporary fact")
        assert memory.forget(mem["id"]) is True
        assert memory.recall("temporary fact") == []


def test_stats():
    with Memory() as memory:
        memory.remember("a fact")
        memory.add_rule("a rule")
        stats = memory.stats()
        assert stats["memories"] == 1
        assert stats["rules"] == 1
