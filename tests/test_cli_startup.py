"""Startup paths that only break in a build nobody can attach a debugger to.

A frozen windowed .exe has no console: ``sys.stdin`` is ``None``, not a closed
stream. The app crashed on its first launch with

    AttributeError: 'NoneType' object has no attribute 'isatty'

inside the handler meant to report failures, so the user got an error dialog
about the error dialog. These tests pin the environment, not just the call.
"""

from __future__ import annotations

import sys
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


def test_a_frozen_build_with_no_screen_does_not_open_the_installer(monkeypatch):
    """The wizard is a window, so a headless machine must not try to show it.

    This is what hung the Windows and macOS CI jobs for forty minutes: a test
    ran the real entrypoint, `_offer_install()` saw `sys.frozen`, and a modal
    tkinter dialog waited for a click a headless runner can never send.

    Note what the condition is *not*: "no console". A windowed build always has
    no console and usually has a desktop, and conflating the two is what made a
    downloaded .exe do nothing at all. The guard asks `_has_display()`.
    """
    import sys

    from ultron import cli, installer

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("ULTRON_SKIP_INSTALL", raising=False)
    monkeypatch.delenv("ULTRON_NO_ONBOARDING", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(installer, "is_installed", lambda: False)
    monkeypatch.setattr(cli, "_has_display", lambda: False)  # no screen anywhere

    called = {"wizard": False}

    def wizard():
        called["wizard"] = True
        raise AssertionError("a modal dialog must not be opened")

    monkeypatch.setattr("ultron.install_wizard.run_wizard", wizard)

    class Detached:
        def isatty(self):
            return False

    monkeypatch.setattr(cli.sys, "stdin", Detached())
    assert cli._offer_install() is False
    assert called["wizard"] is False


def test_the_installer_is_still_offered_when_someone_can_click(monkeypatch):
    """The guard must not break the feature it protects."""
    import sys

    from ultron import cli, installer

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("ULTRON_SKIP_INSTALL", raising=False)
    monkeypatch.delenv("ULTRON_NO_ONBOARDING", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(installer, "is_installed", lambda: False)

    called = {"wizard": False}

    def wizard():
        called["wizard"] = True
        # The contract: a wizard signals once its window is on screen; the
        # launcher waits for that signal before deciding anything.
        from ultron import install_wizard

        install_wizard.WINDOW_UP.set()
        return 0

    monkeypatch.setattr("ultron.install_wizard.run_wizard", wizard)

    class Terminal:
        def isatty(self):
            return True

    monkeypatch.setattr(cli.sys, "stdin", Terminal())
    # A terminal is not the same thing as a screen: the wizard is a window, so
    # what it needs is a display. Headless CI has neither, which is why this is
    # faked rather than assumed.
    monkeypatch.setattr(cli, "_has_display", lambda: True)
    assert cli._offer_install() is True
    assert called["wizard"] is True


def test_show_message_never_opens_a_modal_window_under_pytest(monkeypatch):
    """This is the actual line the CI log stopped on.

    `_launch_gui_or_help` falls back to `_show_message` when PyQt6 is missing —
    which it is in CI — so a message box opened and waited for a click. The
    guard belongs here, not only in the installer offer.
    """
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/x.py::test_y")
    opened = {"tk": False}

    class FakeTk:
        def __init__(self):
            opened["tk"] = True

    monkeypatch.setitem(sys.modules, "tkinter", type(sys)("tkinter"))
    monkeypatch.setattr("tkinter.Tk", FakeTk, raising=False)

    assert cli._show_message("Ultron", "brak GUI") is False
    assert opened["tk"] is False, "a modal window must not be created"


def test_show_message_refuses_without_a_console(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    opened = {"tk": False}

    class FakeTk:
        def __init__(self):
            opened["tk"] = True

    monkeypatch.setitem(sys.modules, "tkinter", type(sys)("tkinter"))
    monkeypatch.setattr("tkinter.Tk", FakeTk, raising=False)

    class Detached:
        def isatty(self):
            return False

    monkeypatch.setattr(cli.sys, "stdin", Detached())
    assert cli._show_message("Ultron", "brak GUI") is False
    assert opened["tk"] is False


def test_a_failing_first_run_step_cannot_stop_the_app_from_starting(monkeypatch):
    """The exact failure the user hit, at the level above the specific bug.

    `_first_run_onboarding` raised AttributeError on a windowed build, and the
    exception went all the way out through `main` — so a one-time permissions
    question made the whole app unlaunchable. The fix for that call is in
    `_interactive`; this is the guarantee that the next such call cannot do the
    same thing.
    """
    from ultron import cli

    monkeypatch.setattr(cli, "_offer_install", lambda: False)
    monkeypatch.setattr(cli, "_first_run_install_shortcut", lambda: (_ for _ in ()).throw(RuntimeError("skrót")))
    monkeypatch.setattr(cli, "_first_run_onboarding", lambda args: (_ for _ in ()).throw(AttributeError("isatty")))
    monkeypatch.setattr(cli, "build_parser", lambda: type("P", (), {
        "parse_args": lambda self, argv: SimpleNamespace(func=lambda a: 0, command="chat")
    })())

    assert cli.main([]) == 0, "aplikacja musi wystartować mimo błędu w kroku pierwszego uruchomienia"


def test_a_frozen_build_with_no_stdin_survives_the_whole_onboarding_path(monkeypatch):
    """`sys.stdin is None` is what a windowed .exe actually has.

    v0.4.0 called `sys.stdin.isatty()` directly, which is AttributeError on None,
    and that crashed the launch before any window appeared.
    """
    import sys as real_sys

    from ultron import cli

    monkeypatch.setattr(real_sys, "stdin", None)
    monkeypatch.delenv("ULTRON_NO_ONBOARDING", raising=False)

    assert cli._interactive() is False
    # And the call site that crashed must not raise now.
    cli._first_run_onboarding(SimpleNamespace(command="chat"))


# ── the CLI face of hardware ─────────────────────────────────────────────
def test_volume_reports_the_reason_when_there_is_no_mixer(capsys, monkeypatch):
    """A machine with no mixer must say so, and fail, not print False.

    The container this runs in has no pactl and no amixer, which is exactly the
    situation a headless user hits. The command has to explain itself.
    """
    from ultron import hardware

    monkeypatch.setattr(hardware, "get_volume", lambda: {"ok": False, "error": "no mixer found"})
    code = cli.cmd_hardware(SimpleNamespace(hardware_action="volume", percent=None))
    assert code == 1
    assert "no mixer found" in capsys.readouterr().err


def test_volume_prints_the_level_when_it_can_read_it(capsys, monkeypatch):
    from ultron import hardware

    monkeypatch.setattr(hardware, "get_volume", lambda: {"ok": True, "percent": 42})
    code = cli.cmd_hardware(SimpleNamespace(hardware_action="volume", percent=None))
    assert code == 0
    assert "42%" in capsys.readouterr().out


def test_setting_volume_passes_the_number_through(capsys, monkeypatch):
    from ultron import hardware

    seen = {}

    def fake_set(percent):
        seen["percent"] = percent
        return {"ok": True, "percent": int(percent)}

    monkeypatch.setattr(hardware, "set_volume", fake_set)
    code = cli.cmd_hardware(SimpleNamespace(hardware_action="volume", percent=30))
    assert code == 0
    assert seen["percent"] == 30
    assert "30%" in capsys.readouterr().out


def test_brightness_is_a_separate_command_not_a_volume_alias(capsys, monkeypatch):
    """The two share a handler but must not share the underlying call."""
    from ultron import hardware

    monkeypatch.setattr(hardware, "get_brightness", lambda: {"ok": True, "percent": 77})
    monkeypatch.setattr(hardware, "get_volume", lambda: {"ok": True, "percent": 11})
    code = cli.cmd_hardware(SimpleNamespace(hardware_action="brightness", percent=None))
    assert code == 0
    assert "77%" in capsys.readouterr().out


def test_doctor_reports_hardware_honestly(capsys, monkeypatch):
    """A desktop with no backlight should say so in `doctor`, not later.

    The agent offers volume and brightness as tools now, so the report has to
    match what the machine can actually do.
    """
    from ultron import hardware
    from ultron.config import Settings

    monkeypatch.setattr(Settings, "load", classmethod(lambda cls: Settings(openai_api_key="")))
    monkeypatch.setattr(
        hardware,
        "capabilities",
        lambda: {
            "volume": {"available": True, "reason": ""},
            "brightness": {"available": False, "reason": "no backlight here"},
        },
    )
    # `doctor` probes the network and the model; those are not the subject.
    monkeypatch.setattr(cli, "LLMClient", lambda *a, **k: type("L", (), {"chat": lambda *x, **y: None, "close": lambda *x: None})(), raising=False)

    code = cli.cmd_doctor(SimpleNamespace())
    out = capsys.readouterr().out
    assert "hardware:" in out
    assert "volume=yes" in out
    assert "brightness=no" in out
    assert "no backlight here" in out
    assert code == 0


def test_doctor_survives_a_hardware_probe_that_raises(capsys, monkeypatch):
    """`doctor` exists to survive a broken machine; it must not die of one.

    This was a real bug in the first version of the hardware report: a probe
    that raised ended the whole diagnostic and the user learned nothing at all.
    """
    from ultron import hardware
    from ultron.config import Settings

    monkeypatch.setattr(Settings, "load", classmethod(lambda cls: Settings(openai_api_key="")))

    def explode():
        raise RuntimeError("boom")

    monkeypatch.setattr(hardware, "capabilities", explode)
    monkeypatch.setattr(cli, "LLMClient", lambda *a, **k: type("L", (), {"chat": lambda *x, **y: None, "close": lambda *x: None})(), raising=False)

    code = cli.cmd_doctor(SimpleNamespace())
    out = capsys.readouterr().out
    assert "hardware:" in out
    assert "unknown" in out and "boom" in out
    assert code == 0


def test_mute_uses_the_same_exit_code_contract_as_volume(capsys, monkeypatch):
    """A script checking the exit code must be told the truth.

    The first version printed the dict and always returned 0, so a failed mute
    on a machine with no mixer looked like success to anything scripting it.
    """
    from ultron import hardware

    monkeypatch.setattr(hardware, "toggle_mute", lambda: {"ok": False, "error": "no mixer found"})
    assert cli.cmd_hardware(SimpleNamespace(hardware_action="mute")) == 1
    assert "no mixer found" in capsys.readouterr().err

    monkeypatch.setattr(hardware, "toggle_mute", lambda: {"ok": True, "muted": True})
    assert cli.cmd_hardware(SimpleNamespace(hardware_action="mute")) == 0


def test_doctor_explains_what_the_plan_detector_looks_for(capsys, monkeypatch):
    """"Why did it plan that?" should not require reading the source."""
    from ultron.config import Settings

    monkeypatch.setattr(Settings, "load", classmethod(lambda cls: Settings(openai_api_key="")))
    monkeypatch.setattr(cli, "LLMClient", lambda *a, **k: type("L", (), {"chat": lambda *x, **y: None, "close": lambda *x: None})(), raising=False)

    cli.cmd_doctor(SimpleNamespace())
    out = capsys.readouterr().out
    assert "planning:" in out
    assert "threshold=" in out
    assert "verbs=" in out


def test_doctor_starts_by_saying_which_version_this_is(capsys, monkeypatch):
    """The first question asked of every bug report, answered before it is asked.

    A user reported a crash from a release that had already been fixed. Nothing
    in the output they sent — and nothing in the dialog — said which version it
    was, so the first reply had to be a question. `doctor` now leads with the
    version and whether this copy is the packaged app or a source checkout,
    because those two fail in different ways.
    """
    from ultron import __version__
    from ultron.config import Settings

    monkeypatch.setattr(Settings, "load", classmethod(lambda cls: Settings(openai_api_key="")))
    from ultron import cli

    cli.cmd_doctor(type("Args", (), {})())
    out = capsys.readouterr().out
    assert out.startswith("\n") or "version:" in out
    assert f"version:   {__version__}" in out
    assert "ze źródeł" in out or "gotowa aplikacja" in out
