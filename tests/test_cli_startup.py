"""Startup paths that only break in a build nobody can attach a debugger to.

A frozen windowed .exe has no console: ``sys.stdin`` is ``None``, not a closed
stream. The app crashed on its first launch with

    AttributeError: 'NoneType' object has no attribute 'isatty'

inside the handler meant to report failures, so the user got an error dialog
about the error dialog. These tests pin the environment, not just the call.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ultron import cli


@pytest.fixture
def no_console(monkeypatch):
    """The exact state of a PyInstaller windowed process."""
    monkeypatch.setattr(cli.sys, "stdin", None)


@pytest.fixture
def isolated_home(monkeypatch, tmp_path):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    monkeypatch.delenv("ULTRON_NO_ONBOARDING", raising=False)
    return tmp_path


def test_interactive_is_false_when_there_is_no_stdin(no_console):
    assert cli._interactive() is False


def test_interactive_survives_a_stream_that_cannot_answer(monkeypatch):
    class Detached:
        """A real case: a stream whose underlying handle is gone."""

        def isatty(self):
            raise ValueError("I/O operation on closed file")

    monkeypatch.delenv("ULTRON_NO_ONBOARDING", raising=False)
    monkeypatch.setattr(cli.sys, "stdin", Detached())
    assert cli._interactive() is False


def test_interactive_is_false_when_redirected(monkeypatch):
    class Pipe:
        def isatty(self):
            return False

    monkeypatch.setattr(cli.sys, "stdin", Pipe())
    monkeypatch.delenv("ULTRON_NO_ONBOARDING", raising=False)
    assert cli._interactive() is False


def test_the_opt_out_variable_still_wins(monkeypatch, no_console):
    monkeypatch.setenv("ULTRON_NO_ONBOARDING", "1")
    assert cli._interactive() is False


def test_onboarding_does_not_crash_the_first_launch(no_console, isolated_home):
    """The regression itself: a doubled-clicked .exe must reach the GUI."""
    cli._first_run_onboarding(SimpleNamespace(command="gui"))  # must not raise


def test_onboarding_is_skipped_for_every_command_without_a_console(no_console, isolated_home):
    for command in ("gui", "chat", "doctor", "brain", "attention", "forge", "heal"):
        cli._first_run_onboarding(SimpleNamespace(command=command))


def test_chat_without_a_console_says_how_to_use_it(no_console, isolated_home, capsys):
    """Booting the whole agent and then calling input() is a wasted failure."""
    booted = {"yes": False}

    def fake_boot(settings=None):
        booted["yes"] = True
        raise AssertionError("must not boot just to discover there is no console")

    cli._boot = fake_boot
    try:
        code = cli.cmd_chat(SimpleNamespace(message=None))
    except AssertionError:
        pytest.fail("cmd_chat booted the agent before checking for a console")

    assert code == 2
    assert booted["yes"] is False, "a refusal must cost nothing"
    printed = capsys.readouterr().out
    assert "ultron gui" in printed and "-m" in printed
