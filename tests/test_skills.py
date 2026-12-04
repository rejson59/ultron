"""Manifests and the hot-loading registry."""

from __future__ import annotations

from pathlib import Path

import pytest

from ultron.skills.manifest import ManifestError, SkillManifest
from ultron.skills.registry import SkillRegistry


def _write_skill(root: Path, name: str, description: str = "does a thing", code: str | None = None, version: str = "1.0.0") -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    SkillManifest(name=name, description=description, version=version).save(directory / "manifest.json")
    (directory / "skill.py").write_text(
        code
        or "def execute(**kwargs):\n    return {'ok': True, 'name': '" + name + "'}\n",
        encoding="utf-8",
    )
    return directory


class TestManifest:
    def test_rejects_bad_names(self):
        for bad in ("Upper", "has space", "1leading", "a", ""):
            with pytest.raises(ManifestError):
                SkillManifest.from_dict({"name": bad, "description": "x"})

    def test_requires_description(self):
        with pytest.raises(ManifestError):
            SkillManifest.from_dict({"name": "valid_name"})

    def test_roundtrip(self, tmp_path):
        manifest = SkillManifest(name="round_trip", description="d", triggers=["go"], permissions={"network": False})
        manifest.save(tmp_path / "m.json")
        loaded = SkillManifest.load(tmp_path / "m.json")
        assert loaded.name == "round_trip"
        assert loaded.triggers == ["go"]
        assert loaded.permissions["network"] is False

    def test_trigger_scoring(self):
        manifest = SkillManifest(name="count_words", description="count words in text", triggers=["word count"])
        assert manifest.trigger_match("please do a word count") > 0.5
        assert manifest.trigger_match("launch the missiles") < 0.5


class TestRegistry:
    def test_discovers_and_executes(self, tmp_path):
        _write_skill(tmp_path, "echo_skill")
        registry = SkillRegistry([tmp_path])
        registry.discover()
        result = registry.execute("echo_skill", {})
        assert result["ok"] is True
        assert result["result"]["name"] == "echo_skill"

    def test_hot_register(self, tmp_path):
        directory = _write_skill(tmp_path, "late_arrival")
        registry = SkillRegistry([tmp_path])
        registry.discover()
        assert registry.list() == [] or "late_arrival" in [s.manifest.name for s in registry.list()]
        registry.register(directory)
        assert registry.execute("late_arrival", {})["ok"] is True

    def test_unknown_skill_is_reported_not_raised(self, tmp_path):
        registry = SkillRegistry([tmp_path])
        registry.discover()
        result = registry.execute("nope", {})
        assert result["ok"] is False
        assert "Unknown skill" in result["error"]

    def test_broken_import_is_reported(self, tmp_path):
        _write_skill(tmp_path, "broken_one", code="raise RuntimeError('boom')\n")
        registry = SkillRegistry([tmp_path])
        registry.discover()
        result = registry.execute("broken_one", {})
        assert result["ok"] is False
        assert "boom" in result["error"]

    def test_reload_picks_up_changes(self, tmp_path):
        directory = _write_skill(tmp_path, "mutable", code="def execute(**kwargs):\n    return {'v': 1}\n")
        registry = SkillRegistry([tmp_path])
        registry.discover()
        assert registry.execute("mutable", {})["result"]["v"] == 1
        (directory / "skill.py").write_text("def execute(**kwargs):\n    return {'v': 2}\n", encoding="utf-8")
        registry.unload("mutable")
        import sys

        sys.modules.pop("ultron_skill_mutable", None)
        assert registry.execute("mutable", {})["result"]["v"] == 2

    def test_remove_deletes_from_index(self, tmp_path):
        _write_skill(tmp_path, "to_remove")
        registry = SkillRegistry([tmp_path])
        registry.discover()
        assert registry.remove("to_remove") is True
        assert "to_remove" not in [s.manifest.name for s in registry.list()]
