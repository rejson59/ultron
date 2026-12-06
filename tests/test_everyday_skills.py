"""The three everyday skills, loaded from disk the way the app loads them.

These go through the real registry rather than importing the skill modules
directly, because the manifest is half the contract: a skill whose parameters
the loader cannot read is broken even when its Python is fine.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ultron.paths import builtin_skills_dir
from ultron.skills.registry import SkillRegistry

EVERYDAY = ["weather", "calendar", "web_search"]


@pytest.fixture
def registry():
    # The skills are the subject; permission prompts are not. Grant exactly what
    # they need and nothing more, so a regression that starts asking for a new
    # permission still fails here.
    from ultron.permissions import store

    for permission in ("network.read", "files.read", "files.write"):
        store().grant(permission)
    reg = SkillRegistry([builtin_skills_dir()])
    reg.discover()
    return reg


@pytest.mark.parametrize("name", EVERYDAY)
def test_the_manifest_loads_and_names_the_skill(registry, name):
    skill = registry.get(name)
    assert skill.manifest.name == name
    assert skill.manifest.description, "a skill the model cannot read about is a skill it will not call"
    assert skill.builtin is True
    assert skill.manifest.triggers, "triggers are what the matcher matches on"


@pytest.mark.parametrize("name", EVERYDAY)
def test_the_parameters_are_an_object_schema(registry, name):
    """Gemini rejects a tool whose parameters are not an OBJECT with properties."""
    schema = registry.get(name).manifest.parameters
    assert schema["type"] == "OBJECT"
    assert isinstance(schema["properties"], dict)
    for prop, spec in schema["properties"].items():
        assert spec.get("type") in {"STRING", "INTEGER", "NUMBER", "BOOLEAN", "ARRAY", "OBJECT"}, prop


@pytest.mark.parametrize("name", EVERYDAY)
def test_the_entrypoint_runs_with_no_arguments(registry, name, monkeypatch):
    """Every skill must survive being called with nothing — that is what the
    model does when it is unsure, and an exception there looks like a crash."""
    if name == "weather":
        monkeypatch.setattr("ultron.weather._get_json", lambda url, *, timeout=12.0: (_ for _ in ()).throw(RuntimeError("offline")))
    result = registry.execute(name, {})
    assert isinstance(result, dict)
    assert "ok" in result


def test_the_weather_skill_refuses_to_invent_a_temperature(registry, monkeypatch):
    from ultron import weather

    monkeypatch.setattr(
        weather,
        "_get_json",
        lambda url, *, timeout=12.0: (_ for _ in ()).throw(weather.WeatherError("no network. Ultron will not guess a temperature.")),
    )
    result = registry.execute("weather", {"place": "Kraków"})
    assert result["ok"] is True  # the skill ran; the *forecast* failed
    assert result["result"]["ok"] is False
    assert result["result"]["guessed"] is False
    assert "guessed" in result["result"]
    assert "temperature_c" not in result["result"], "a failed forecast must not carry a temperature field"


def test_the_calendar_round_trips_through_the_registry(registry):
    # A date relative to now, not a literal: a test that starts failing on a
    # Tuesday six months from now is a test nobody trusts.
    from datetime import datetime, timedelta

    when = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d 15:00")
    added = registry.execute("calendar", {"action": "add", "title": "Test", "when": when})
    assert added["ok"] is True
    event_id = added["result"]["event"]["id"]

    listed = registry.execute("calendar", {"action": "list", "days": 30})
    titles = [e["title"] for e in listed["result"]["events"]]
    assert "Test" in titles

    cancelled = registry.execute("calendar", {"action": "cancel", "event_id": event_id})
    assert cancelled["result"]["removed"]["title"] == "Test"


def test_the_calendar_guards_against_an_unwritable_path(registry, monkeypatch):
    """A calendar that cannot be read must say so, not quietly start empty."""
    from ultron import calendar_store

    monkeypatch.setattr(calendar_store, "_load", lambda: (_ for _ in ()).throw(calendar_store.CalendarError("kalendarz jest uszkodzony")))
    result = registry.execute("calendar", {"action": "list"})
    assert result["result"]["ok"] is False
    assert "uszkodzony" in result["result"]["error"]


def test_the_search_skill_always_returns_a_citable_shape(registry, monkeypatch):
    from ultron import web_search

    monkeypatch.setattr(
        web_search,
        "search",
        lambda query, language="pl", mode="auto", timeout=12.0: {
            "ok": True,
            "title": "Fotosynteza",
            "extract": "proces",
            "url": "https://pl.wikipedia.org/wiki/Fotosynteza",
            "source": "Wikipedia (pl)",
            "kind": "encyclopedia",
        },
    )
    result = registry.execute("web_search", {"query": "fotosynteza"})
    payload = result["result"]
    assert payload["url"].startswith("https://")
    assert payload["source"]
    assert payload["answer"].endswith(")")


def test_the_search_skill_says_when_it_could_not_check(registry, monkeypatch):
    from ultron import web_search

    monkeypatch.setattr(
        web_search,
        "search",
        lambda query, language="pl", mode="auto", timeout=12.0: (_ for _ in ()).throw(web_search.SearchError("brak sieci")),
    )
    result = registry.execute("web_search", {"query": "cokolwiek"})
    assert result["result"]["ok"] is False
    assert result["result"]["answer"] is None


def test_every_builtin_manifest_is_json_and_unique():
    """One malformed manifest silently removes a skill from the tool list."""
    seen = {}
    for child in sorted(builtin_skills_dir().iterdir()):
        manifest_file = child / "manifest.json"
        if not manifest_file.is_file():
            continue
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
        assert data["name"] == child.name, f"{child.name} declares a different name"
        assert data["name"] not in seen, f"duplicate skill name {data['name']}"
        seen[data["name"]] = Path(child).name
    assert {"weather", "calendar", "web_search"} <= set(seen)


def test_capabilities_counts_what_actually_loads(registry):
    """It said "0 of 21" because `discover()` reads manifests without importing.

    That answer is worse than no answer: a user asking "what can you do" was
    told nothing worked, while everything did.
    """
    result = registry.execute("capabilities", {})
    payload = result["result"]
    assert payload["bundled"] >= 20
    assert payload["loaded"] >= payload["bundled"] - 1, (
        f"only {payload['loaded']} of {payload['bundled']} loaded; "
        f"broken: {[s['name'] for s in payload['skills'] if not s['loaded']]}"
    )
    assert payload["skills"], "a capability report with no skills is not a report"
    # Every entry must be honest about having been imported.
    for skill in payload["skills"]:
        assert "loaded" in skill
        if not skill["loaded"]:
            assert skill.get("error"), f"{skill['name']} is unloaded with no reason"


def test_a_pseudo_filesystem_never_lands_in_the_disk_report(monkeypatch):
    """/proc/kcore claims 128 TB on a 20 GB disk, which buries the real answer."""
    from ultron import space

    assert "/proc" in space.VIRTUAL_ROOTS
    assert "/sys" in space.VIRTUAL_ROOTS

    # And the scan skips them rather than trusting the number.
    import os

    report = space.scan("/", max_entries=2000, budget_s=2.0)
    paths = {os.path.abspath(entry.path) for entry in report.entries}
    leaked = paths & space.VIRTUAL_ROOTS
    assert not leaked, f"the report includes {leaked}"
