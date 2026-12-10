"""What the window says about the program, checked without a window.

Every assertion here is about the *model* the GUI renders, not the rendering
itself — so these tests run on a machine with no Qt at all. That matters: the
bugs they pin were invisible for weeks precisely because nothing could run the
GUI, and a check that needs Qt would have the same blind spot.
"""

from __future__ import annotations

from pathlib import Path

GUI_APP = Path(__file__).resolve().parents[1] / "src" / "ultron" / "gui" / "app.py"


def test_the_window_loads_the_built_in_skills_too():
    """A fresh install has sixteen skills; the window showed zero.

    `UltronWindow` built its registry from `user_skills_dir()` only, so the
    sidebar listed forged skills — and a new user has none. The window said
    "0 skills" while `ultron doctor` said sixteen. Same program, two answers.
    """
    from ultron.paths import builtin_skills_dir
    from ultron.skills.registry import SkillRegistry

    source = GUI_APP.read_text(encoding="utf-8")
    assert "builtin_skills_dir" in source, (
        "the window must load the built-in skills, or a fresh install looks empty"
    )

    registry = SkillRegistry([builtin_skills_dir()])
    registry.discover()
    assert len(registry.list()) >= 10, (
        "the built-ins are the reason the sidebar should not be empty"
    )


def test_a_fresh_registry_reports_which_skills_are_built_in():
    """The counter distinguishes "what it ships with" from "what you taught it".

    Both numbers used to be the same number, which made the tile useless: it
    read the size of the whole registry and called it "skills".
    """
    from ultron.paths import builtin_skills_dir, user_skills_dir
    from ultron.skills.registry import SkillRegistry

    registry = SkillRegistry([builtin_skills_dir(), user_skills_dir()])
    registry.discover()
    built_in = [s for s in registry.list() if getattr(s, "builtin", False)]
    forged = [s for s in registry.list() if not getattr(s, "builtin", False)]
    assert built_in, "the loader must mark built-ins, or the split counts nothing"
    # Every skill is one or the other; nothing may be counted twice or lost.
    assert len(built_in) + len(forged) == len(registry.list())


def test_the_window_does_not_start_on_an_empty_transcript():
    """The welcome panel is the first thing a new user sees.

    Before it, the console opened with one grey sentence and nothing else, and
    the sidebar above it was a column of zeros — which reads as "not working".
    """
    source = GUI_APP.read_text(encoding="utf-8")
    assert "WelcomePanel" in source
    assert "self.welcome" in source
    # The old opening line must be gone: it was the only thing on screen.
    assert "Ready. Paste a traceback into SELF-HEAL" not in source

    # And the panel must actually describe the program, not decorate it.
    # The column titles belong to the dictionary now, so the check follows
    # them there instead of looking for Polish words in the widget source.
    widgets = (GUI_APP.parent / "widgets.py").read_text(encoding="utf-8")
    for key in ("welcome.col.can", "welcome.col.start", "welcome.col.wont"):
        assert key in widgets, f"the welcome panel is missing its '{key}' column"
    from ultron.gui import i18n

    for key in ("welcome.col.can", "welcome.col.start", "welcome.col.wont"):
        assert key in i18n.STRINGS, f"{key} has no text"
