"""Who the assistant thinks you are.

Every test here is about the same line: what was *said* may be repeated as
fact, and what was *inferred* may not. A model given "name: Ania" will decide
Ania is Polish, female and a developer, and state all three with confidence —
so the profile has to make the difference between a fact and a guess visible
in the code, not just in a comment.
"""

from __future__ import annotations

import json

import pytest

from ultron import owner as ow


# ── an empty profile says so ──────────────────────────────────────────────
def test_a_new_profile_knows_nothing():
    assert ow.Owner().is_empty()
    assert ow.Owner().known() == {}


def test_an_empty_profile_tells_the_model_not_to_guess():
    """Omitting the section invites invention. Saying "they have not told you"
    answers the question before it is asked."""
    block = ow.Owner().prompt_block()
    assert "not told you anything" in block
    assert "Do not guess" in block
    assert "nationality" in block and "profession" in block


def test_an_empty_profile_invents_no_name():
    block = ow.Owner().prompt_block()
    for invented in ("John", "user@", "there", "friend"):
        assert invented not in block


# ── stated vs inferred ────────────────────────────────────────────────────
def test_something_the_user_said_reaches_the_prompt():
    person = ow.Owner()
    person.tell("name", "Ania")
    block = person.prompt_block()
    assert "Call them Ania" in block


def test_something_the_assistant_inferred_never_reaches_the_prompt():
    """The whole point. An inference stays a hypothesis for the assistant's
    own use; it must not be replayed as a fact about a person."""
    person = ow.Owner()
    person.infer("pronouns", "she/her")
    block = person.prompt_block()
    assert "she/her" not in block
    assert "pronouns" in block  # listed as not said
    assert person.get("pronouns") == ""


def test_an_inference_does_not_overwrite_what_was_said_without_replacing_it():
    person = ow.Owner()
    person.tell("name", "Ania")
    assert person.get("name") == "Ania"
    person.infer("name", "Anna")
    assert person.get("name") == "", "an inference must not masquerade as stated"


def test_the_prompt_lists_what_is_not_known():
    person = ow.Owner()
    person.tell("name", "Ania")
    block = person.prompt_block()
    assert "Not said, so do not assume" in block
    assert "pronouns" in block and "language" in block


def test_nothing_is_derived_from_other_fields():
    """No gender from a name, no language from a location. The one place a
    language is needed, the program asks."""
    person = ow.Owner()
    person.tell("name", "Andrzej")
    person.tell("context", "Kraków")
    block = person.prompt_block().lower()
    # Word boundaries, not substrings: "he " matches "the ", which is how the
    # first version of this test failed on its own prose rather than the code.
    import re

    for guessed in ("he", "his", "him", "male", "polish", "programmer"):
        assert not re.search(rf"\b{guessed}\b", block), f"derived {guessed!r} from another field"


def test_a_known_language_is_stated_as_a_preference_not_a_fact_about_a_person():
    person = ow.Owner()
    person.tell("language", "polski")
    assert "Answer in polski" in person.prompt_block()


# ── forgetting ────────────────────────────────────────────────────────────
def test_forgetting_one_field_leaves_the_rest():
    person = ow.Owner()
    person.tell("name", "Ania")
    person.tell("language", "polski")
    removed = person.forget("name")
    assert removed == ["name"]
    assert person.get("language") == "polski"
    assert person.get("name") == ""


def test_forgetting_everything_reports_what_it_removed():
    person = ow.Owner()
    person.tell("name", "Ania")
    person.tell("context", "pisze asystenta")
    removed = person.forget()
    assert set(removed) == {"name", "context"}
    assert person.is_empty()


def test_forgetting_something_that_was_never_there_says_so():
    assert ow.Owner().forget("name") == []


def test_an_unknown_field_is_an_error_not_a_silent_write():
    with pytest.raises(KeyError):
        ow.Owner().tell("favourite_colour", "blue")


# ── persistence ───────────────────────────────────────────────────────────
def test_round_trip_keeps_the_source(tmp_path):
    person = ow.Owner()
    person.tell("name", "Ania")
    person.infer("pronouns", "she/her")
    target = tmp_path / "owner.json"
    ow.save(person, target)

    loaded = ow.load(target)
    assert loaded.get("name") == "Ania"
    assert loaded.get("pronouns") == "", "an inference must not become stated on reload"
    assert loaded.fields["pronouns"].source == ow.INFERRED


def test_a_corrupt_profile_is_empty_rather_than_a_crash(tmp_path):
    """A file we cannot read is not evidence about a person."""
    target = tmp_path / "owner.json"
    target.write_text("{not json", encoding="utf-8")
    assert ow.load(target).is_empty()


def test_an_unknown_field_in_the_file_is_ignored(tmp_path):
    target = tmp_path / "owner.json"
    target.write_text(json.dumps({"fields": {
        "name": {"value": "Ania", "source": "stated"},
        "shoe_size": {"value": "42", "source": "stated"},
    }}), encoding="utf-8")
    person = ow.load(target)
    assert person.get("name") == "Ania"
    assert "shoe_size" not in person.fields


def test_saving_is_atomic(tmp_path):
    """A half-written profile is worse than none: it would lose a name and
    keep an inference."""
    person = ow.Owner()
    person.tell("name", "Ania")
    target = tmp_path / "owner.json"
    ow.save(person, target)
    assert target.exists()
    assert not target.with_suffix(".tmp").exists()
    assert json.loads(target.read_text(encoding="utf-8"))["fields"]["name"]["value"] == "Ania"


def test_the_profile_goes_into_the_memory_context(tmp_path, monkeypatch):
    """Written, saved, and wired in are three different things."""
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    person = ow.Owner()
    person.tell("name", "Ania")
    ow.save(person)

    from ultron.memory import Memory

    context = Memory(tmp_path / "memory.db").build_context("co robimy")
    assert "ABOUT THE PERSON" in context
    assert "Call them Ania" in context


# ── the CLI ───────────────────────────────────────────────────────────────
def test_the_cli_says_it_does_not_know_rather_than_being_blank(capsys, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from ultron import cli

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    code = cli.cmd_whoami(SimpleNamespace(whoami_action="show", key=None, value=[]))
    assert code == 0
    out = capsys.readouterr().out
    assert "will not guess" in out
    assert "ultron whoami set name" in out


def test_the_cli_sets_and_shows(capsys, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from ultron import cli

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    assert cli.cmd_whoami(SimpleNamespace(whoami_action="set", key="name", value=["Ania"])) == 0
    capsys.readouterr()
    assert cli.cmd_whoami(SimpleNamespace(whoami_action="show", key=None, value=[])) == 0
    assert "name" in capsys.readouterr().out


def test_the_cli_rejects_an_unknown_field(capsys, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from ultron import cli

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    code = cli.cmd_whoami(SimpleNamespace(whoami_action="set", key="shoe", value=["42"]))
    assert code == 2
    assert "unknown field" in capsys.readouterr().out


def test_the_cli_forgets(capsys, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from ultron import cli

    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    cli.cmd_whoami(SimpleNamespace(whoami_action="set", key="name", value=["Ania"]))
    capsys.readouterr()
    assert cli.cmd_whoami(SimpleNamespace(whoami_action="forget", key=None, value=[])) == 0
    assert "forgotten" in capsys.readouterr().out
    assert ow.load().is_empty()


def test_the_whoami_subcommand_parses():
    from ultron import cli

    parser = cli.build_parser()
    args = parser.parse_args(["whoami", "set", "name", "Ania"])
    assert args.whoami_action == "set"
    assert args.key == "name"
    assert args.value == ["Ania"]
    assert parser.parse_args(["whoami"]).whoami_action == "show"
