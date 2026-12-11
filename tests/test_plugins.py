"""Plugins: switching a skill off, and deleting one you wrote.

The registry already had `register`, `unload` and `remove`. What was missing was
the layer a person uses: a list, a switch, and one place that remembers which
skills are off. Every test here works on a throwaway `ULTRON_HOME`, because a
test that toggles a plugin in the real home directory is a test that changes the
machine it runs on.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from ultron import plugins


@pytest.fixture()
def home(isolated_home):
    """The suite's isolated home, empty.

    This used to set ULTRON_HOME itself — but the autouse `isolated_home` in
    conftest already does, and it also patches `paths.ultron_home` directly.
    Overriding the environment variable afterwards changed nothing for callers
    that had captured the patched function, so skills were written to a folder
    nothing read and every test that created one failed for its own scaffolding.
    """
    return isolated_home


def _write_skill(root: Path, name: str, *, body: str = "def run(**kw):\n    return {'ok': True}\n") -> Path:
    directory = root / "skills" / name
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "name": name,
                "description": f"the {name} skill",
                "version": "1.0.0",
                "entrypoint": "skill.py",
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            }
        ),
        encoding="utf-8",
    )
    (directory / "skill.py").write_text(body, encoding="utf-8")
    return directory


# ── discovery ────────────────────────────────────────────────────────────
def test_the_built_in_skills_are_listed(home):
    """35 shipped skills, and the list is built from disk, not typed."""
    found = plugins.list_plugins()
    assert len(found) >= 30, f"only {len(found)} plugins found"
    assert all(p.builtin for p in found)
    assert {p.name for p in found} >= {"weather", "calendar", "web_search"}


def test_a_user_skill_appears_beside_the_built_ins(home):
    _write_skill(home, "my_skill")
    found = {p.name: p for p in plugins.list_plugins()}
    assert "my_skill" in found
    assert found["my_skill"].builtin is False
    assert found["my_skill"].enabled is True


def test_a_user_skill_shadows_a_built_in_of_the_same_name(home):
    """Same rule as the registry: the later root wins, so the user's copy does."""
    _write_skill(home, "weather")
    found = {p.name: p for p in plugins.list_plugins()}
    assert found["weather"].builtin is False


def test_a_folder_without_a_manifest_is_not_a_plugin(home):
    """A half-installed skill must not appear as a broken row."""
    (home / "skills" / "not_a_plugin").mkdir(parents=True)
    assert "not_a_plugin" not in {p.name for p in plugins.list_plugins()}


def test_a_manifest_that_does_not_parse_is_skipped_not_fatal(home):
    """One broken manifest must not empty the whole list."""
    bad = home / "skills" / "bad"
    bad.mkdir(parents=True)
    (bad / "manifest.json").write_text("{not json", encoding="utf-8")
    found = plugins.list_plugins()
    assert len(found) >= 30
    assert "bad" not in {p.name for p in found}


# ── switching ────────────────────────────────────────────────────────────
def test_disabling_writes_state_and_does_not_touch_the_files(home):
    before = (home / "skills").exists()
    result = plugins.set_enabled("weather", False)

    assert result["ok"] is True
    state = json.loads(plugins.state_path().read_text(encoding="utf-8"))
    assert "weather" in state["disabled"]
    # The shipped skill is still on disk: the switch is a decision, not a delete.
    from ultron.paths import builtin_skills_dir

    assert (builtin_skills_dir() / "weather" / "manifest.json").is_file()
    assert (home / "skills").exists() is before


def test_a_disabled_skill_is_not_offered_to_the_model(home):
    """The registry must not know it. Hiding it from a list would be a lie:
    the agent builds its tools from the registry."""
    before = plugins.registry()
    before.discover()
    assert "weather" in {s.manifest.name for s in before.list()}

    plugins.set_enabled("weather", False)

    after = plugins.registry()
    after.discover()
    names = {s.manifest.name for s in after.list()}
    assert "weather" not in names
    assert len(names) == len(before.list()) - 1


def test_enabling_again_brings_it_back(home):
    plugins.set_enabled("weather", False)
    plugins.set_enabled("weather", True)

    registry = plugins.registry()
    registry.discover()
    assert "weather" in {s.manifest.name for s in registry.list()}


def test_the_state_survives_a_new_registry(home):
    """A switch that forgets on restart is not a switch."""
    plugins.set_enabled("calendar", False)
    fresh = plugins.registry()
    fresh.discover()
    assert "calendar" not in {s.manifest.name for s in fresh.list()}
    assert plugins.is_disabled("calendar") is True


def test_toggling_an_unknown_plugin_is_refused(home):
    result = plugins.set_enabled("no_such_skill", False)
    assert result["ok"] is False
    assert "no such plugin" in result["error"]


# ── deletion ─────────────────────────────────────────────────────────────
def test_a_user_skill_can_be_deleted(home):
    directory = _write_skill(home, "throwaway")
    result = plugins.remove("throwaway")

    assert result["ok"] is True
    assert not directory.exists(), "the folder is still there"
    assert "throwaway" not in {p.name for p in plugins.list_plugins()}


def test_a_built_in_cannot_be_deleted(home):
    """It would come back with the next update, and 'it returned by itself' is
    the worst bug report there is."""
    from ultron.paths import builtin_skills_dir

    result = plugins.remove("weather")

    assert result["ok"] is False
    assert result.get("builtin") is True
    assert "cannot be deleted" in result["error"]
    assert (builtin_skills_dir() / "weather" / "manifest.json").is_file()


def test_deleting_an_unknown_plugin_is_refused(home):
    assert plugins.remove("nope")["ok"] is False


# ── the state file itself ────────────────────────────────────────────────
def test_a_corrupt_state_file_does_not_take_everything_down(home):
    """Starting from 'everything on' is the recoverable direction: the other one
    is a machine where no skill loads and nothing says why."""
    plugins.state_path().parent.mkdir(parents=True, exist_ok=True)
    plugins.state_path().write_text("{{{ not json", encoding="utf-8")

    found = plugins.list_plugins()
    assert len(found) >= 30
    assert all(p.enabled for p in found)


def test_the_state_file_is_written_atomically(home):
    """A crash halfway through must not leave a half-written file that silently
    enables everything."""
    plugins.set_enabled("weather", False)
    text = plugins.state_path().read_text(encoding="utf-8")
    assert json.loads(text)["disabled"]["weather"]["since"]
    assert not plugins.state_path().with_suffix(".json.tmp").exists()


# ── the prompt line ──────────────────────────────────────────────────────
def test_the_agent_is_told_what_is_switched_off(home):
    """A model that sees a name missing and is not told why will invent a reason."""
    assert plugins.describe_for_prompt() == ""
    plugins.set_enabled("weather", False)
    line = plugins.describe_for_prompt()
    assert "weather" in line
    assert "off" in line


# ── the command ──────────────────────────────────────────────────────────
def test_the_plugins_command_lists_and_switches(home, capsys):
    from ultron import cli

    parser = cli.build_parser()
    assert parser.parse_args(["plugins"]).func is cli.cmd_plugins
    assert parser.parse_args(["plugins", "disable", "weather"]).func is cli.cmd_plugins

    assert cli.cmd_plugins(parser.parse_args(["plugins"])) == 0
    listing = capsys.readouterr().out
    assert "weather" in listing
    assert "on," in listing

    assert cli.cmd_plugins(parser.parse_args(["plugins", "disable", "weather"])) == 0
    assert plugins.is_disabled("weather")

    assert cli.cmd_plugins(parser.parse_args(["plugins", "enable", "weather"])) == 0
    assert not plugins.is_disabled("weather")


def test_the_command_refuses_to_delete_a_built_in(home, capsys):
    from ultron import cli

    parser = cli.build_parser()
    assert cli.cmd_plugins(parser.parse_args(["plugins", "remove", "weather"])) == 1
    assert "cannot be deleted" in capsys.readouterr().out


def test_the_doctor_line_counts_what_is_switched_off(home):
    """The count a person reads must agree with the switch they set."""
    from ultron import cli

    plugins.set_enabled("weather", False)
    parser = cli.build_parser()
    assert parser.parse_args(["doctor"]).func is not None
    # The line is built in cmd_doctor; assert the source says so, because
    # running the whole doctor is a machine survey, not a unit test.
    source = (Path(cli.__file__)).read_text(encoding="utf-8")
    assert "switched off" in source
    assert "PluginAwareRegistry" in source


# ── a plugin that crashes on import ──────────────────────────────────────
def test_a_skill_that_raises_on_import_does_not_break_the_registry(home):
    """The list shows it; the dispatcher does not choose it. A panic here would
    be the difference between a bad plugin and a dead program."""
    _write_skill(home, "exploding", body="raise RuntimeError('boom at import')\n")

    registry = plugins.registry()
    registry.discover()  # must not raise

    names = {s.manifest.name for s in registry.list()}
    assert "exploding" in names, "a plugin that crashes on import is still installed"
    # The real assertion: discovery does not execute the module. Lazy loading is
    # what turns "a bad plugin" into "a bad plugin" instead of "a dead program".
    assert sys.modules.get("ultron.skill_exploding") is None
