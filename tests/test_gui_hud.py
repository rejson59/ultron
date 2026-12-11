"""The HUD's logic, and the layout mistake that a screenshot job caught.

Two kinds of test live here on purpose:

* the state machine and step tracking are plain Python, so they run everywhere
* the structural rule — *every widget the window keeps must be in a layout* —
  is checked against the source, because the bug it guards against
  (`self.transcript = Transcript()` added to a splitter that was never added to
  anything, so Qt destroyed both) needs no display to detect and did reach a
  user-facing state: no conversation could ever appear.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "src" / "ultron" / "gui"


# ── the step tracker: plain Python, no Qt ─────────────────────────────
def _tracker():
    """The tracker's classes, pulled out of the source without importing Qt.

    ``hud`` imports PyQt6 at module level, which fails on a machine without the
    Qt system libraries — including the one where this file runs. The tracker
    and the step card are plain Python, so they are extracted by name with AST
    and exec'd with a tiny stub for the three things they touch. The stub is
    removed afterwards: `conftest` fails a test that leaves one in sys.modules.
    """
    import ast
    import types

    source = (GUI / "hud.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    wanted = {"Step", "StepTracker"}
    pieces = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in wanted:
            # `ast.get_source_segment` starts at the `class` keyword and drops
            # decorators, so `@dataclass` would be lost and Step would lose its
            # generated __init__. Put it back.
            decorators = "\n".join(
                "@" + ast.get_source_segment(source, d) for d in node.decorator_list)
            segment = ast.get_source_segment(source, node)
            pieces.append(f"{decorators}\n{segment}" if decorators else segment)
        elif isinstance(node, ast.Assign):
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id in ("STATES",):
                pieces.append(ast.get_source_segment(source, node))
    assert len(pieces) >= 2, "nie znaleziono klas trackera w hud.py"

    # Just enough of the standard library for the dataclass and typing.
    from dataclasses import dataclass, field
    from typing import Any, Dict, List, Optional

    # `@dataclass` looks its own module up in sys.modules to resolve string
    # annotations; without a real entry it fails on `__dict__ of None`.
    stub = types.ModuleType("hud_logic")
    namespace: dict = stub.__dict__
    namespace.update({
        "__name__": "hud_logic", "dataclass": dataclass, "field": field,
        "Any": Any, "Dict": Dict, "List": List, "Optional": Optional,
        "time": __import__("time"),
        # `Step.to_html` reads the palette and escapes text; both are simple.
        "theme": types.SimpleNamespace(
            MUTED="#8b98a5", GREEN="#34d399", RED="#f43f5e", PANEL_2="#121923",
            MONO="monospace", CYAN="#22d3ee", AMBER="#fbbf24",
            CARD_OK="#0f1d1a", CARD_RUNNING="#141b28", CARD_FAILED="#20141a",
            # Read by `detail_html`; the stub has to know every colour the
            # class touches, the same way the Qt stub must know every widget.
            TEXT="#e6edf3", PANEL="#0d1117",
        ),
        "html": __import__("html"),
        "t": lambda key, **fmt: key,
    })
    sys.modules["hud_logic"] = stub
    try:
        exec(compile("\n\n".join(pieces), "hud.py", "exec"), namespace)  # noqa: S102
    finally:
        for name in ("PyQt6.QtWidgets", "PyQt6.QtGui", "PyQt6.QtCore", "PyQt6",
                     "hud_logic"):
            sys.modules.pop(name, None)
    return namespace


def test_a_tool_event_opens_a_step_and_the_result_closes_it():
    ns = _tracker()
    tracker = ns["StepTracker"]()
    tracker.handle({"kind": "tool", "tool": "disk_report", "args": {"path": "C:/"}})
    assert [s.name for s in tracker.steps] == ["disk_report"]
    assert tracker.steps[0].ok is None  # still running

    tracker.handle({"kind": "tool_result", "tool": "disk_report", "result": "ok"})
    assert tracker.steps[0].ok is True
    assert tracker.steps[0].duration is not None


def test_a_failed_tool_is_marked_failed_not_merely_finished():
    ns = _tracker()
    tracker = ns["StepTracker"]()
    tracker.handle({"kind": "tool", "tool": "read", "args": {}})
    tracker.handle({"kind": "tool_error", "tool": "read", "error": "brak pliku"})
    assert tracker.steps[0].ok is False


def test_a_result_without_a_tool_name_closes_the_most_recent_step():
    """The agent does not always echo the name back. Guessing wrong is worse
    than leaving a card open, so it closes the newest one."""
    ns = _tracker()
    tracker = ns["StepTracker"]()
    tracker.handle({"kind": "tool", "tool": "a", "args": {}})
    tracker.handle({"kind": "result"})
    assert tracker.steps[0].ok is True


def test_counts_match_the_steps_that_ran():
    ns = _tracker()
    tracker = ns["StepTracker"]()
    for name in ("weather", "weather", "search"):
        tracker.handle({"kind": "tool", "tool": name, "args": {}})
    assert tracker.counts() == {"weather": 2, "search": 1}


def test_an_unknown_event_does_nothing():
    ns = _tracker()
    tracker = ns["StepTracker"]()
    assert tracker.handle({"kind": "thinking"}) is None
    assert tracker.steps == []


def test_the_step_card_says_how_long_it_took():
    ns = _tracker()
    tracker = ns["StepTracker"]()
    step = tracker.begin("disk_report", {"path": "C:/"})
    step.finished = step.started + 0.183
    step.ok = True
    card = step.to_html()
    assert "183 ms" in card
    assert "disk_report" in card


def test_a_slow_step_is_shown_in_seconds():
    ns = _tracker()
    tracker = ns["StepTracker"]()
    step = tracker.begin("forge", {})
    step.finished = step.started + 4.2
    step.ok = True
    assert "4.2 s" in step.to_html()


# ── the orb's state machine ───────────────────────────────────────────
def test_the_orb_draws_every_state_it_claims_to_have():
    source = (GUI / "hud.py").read_text(encoding="utf-8")
    states = re.search(r"STATES = \{(.*?)\n\}", source, re.S)
    assert states
    for name in ("idle", "listening", "thinking", "acting", "muted", "error"):
        assert f'"{name}"' in states.group(1), name


def test_every_orb_state_has_a_tooltip_in_both_languages():
    from ultron.gui import i18n

    for state in ("idle", "listening", "thinking", "acting", "muted", "error"):
        entry = i18n.STRINGS[f"orb.{state}"]
        assert entry["pl"] and entry["en"], state


def test_the_orb_is_still_when_idle():
    """A quiet application should look quiet. The rings are skipped in `idle`."""
    source = (GUI / "hud.py").read_text(encoding="utf-8")
    block = source.split("def paintEvent", 1)[1].split("def ", 1)[0]
    assert 'self._state != "idle"' in block


def test_no_animation_runs_while_the_window_is_hidden():
    source = (GUI / "hud.py").read_text(encoding="utf-8")
    assert "if not self.isVisible():" in source


# ── the structural rule that caught a destroyed widget ────────────────
def test_every_kept_widget_is_added_to_a_layout():
    """The bug: `self.transcript = Transcript()` was put into a QSplitter that
    was never added to any layout. Python still had the name; Qt had deleted the
    object, because the splitter that owned it was garbage collected. The
    transcript could therefore never appear.

    Rule: a widget assigned to `self.<name>` and later given a `layout` must
    also be handed to some layout, directly or through a container that is.
    This checks the containers explicitly rather than trying to parse Qt.
    """
    source = (GUI / "app.py").read_text(encoding="utf-8")
    # Every local container that receives widgets must itself be added.
    containers = set(re.findall(r"(\w+) = QSplitter\(", source))
    containers |= set(re.findall(r"(\w+) = QWidget\(\)", source))
    for name in sorted(containers):
        # QWidget() instances used as a page are returned; splitters are not.
        if re.search(rf"(\w+)\.addWidget\(\s*{name}\b", source):
            continue  # added to another container
        if re.search(rf"return {name}\b", source):
            continue  # returned to a caller that adds it
        if not re.search(rf"{name}\.add\w+\(", source):
            continue  # does not hold other widgets, nothing to orphan
        if re.search(rf"{name}\.addWidget\(", source) and re.search(
                rf"layout\.addWidget\(\s*{name}\b", source):
            continue
        if re.search(rf"layout\.addWidget\(\s*{name}\b", source):
            continue
        pytest.fail(
            f"`{name}` receives widgets but is never added to a layout, "
            "so Qt will destroy it and everything inside it"
        )


def test_the_transcript_lives_inside_the_console_tab():
    source = (GUI / "app.py").read_text(encoding="utf-8")
    assert "split.addWidget(self.transcript)" in source
    assert "layout.addWidget(split" in source


def test_the_window_routes_all_events_through_one_handler():
    """"Three separate connections would drift the first time somebody added a
    fifth consumer."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    assert "worker.event.connect(self._on_event)" in source
    assert "worker.event.connect(self.trace.add_event)" not in source
    handler = source.split("def _on_event", 1)[1].split("def ", 1)[0]
    for consumer in ("self.trace.add_event", "self.steps.handle", "self.orb.set_state",
                     "self.counter.bump"):
        assert consumer in handler, consumer


def test_the_orb_never_claims_idle_while_a_turn_is_running():
    source = (GUI / "app.py").read_text(encoding="utf-8")
    busy = source.split("def _set_busy", 1)[1].split("def ", 1)[0]
    assert 'self.orb.set_state("thinking")' in busy
    assert 'self.orb.set_state("idle")' in busy


def test_the_renderers_put_the_palette_on_the_application():
    """A screenshot from an unstyled window is a lie about the product.

    Both render scripts once built the window without ever setting the
    stylesheet, so the frames came back white while the app itself was dark.
    The rule: whoever creates the QApplication calls `theme.apply(app)`.
    """
    for script in ("gui_render.py", "gui_screenshot.py"):
        source = (ROOT / "scripts" / script).read_text(encoding="utf-8")
        assert "theme.apply(app)" in source, (
            f"{script} builds a window without applying the palette — "
            "the screenshot would not show the real look"
        )


def test_the_palette_is_applied_in_exactly_one_place():
    """`theme.apply` is the only setter, so no caller can half-apply it."""
    theme_source = (GUI / "theme.py").read_text(encoding="utf-8")
    assert "def apply(app)" in theme_source
    app_source = (GUI / "app.py").read_text(encoding="utf-8")
    assert app_source.count("setStyleSheet(theme.STYLESHEET)") == 0, (
        "app.py sets the stylesheet by hand instead of calling theme.apply"
    )
    assert "theme.apply(app)" in app_source


def test_the_autonomy_level_is_a_word_not_a_settings_value():
    """`AUTONOMIA: FULL` was English in a Polish window.

    The level is stored as full/tiered/confirm; every stored value must have a
    translation, so a new level cannot appear half-translated.
    """
    from ultron.gui import i18n

    i18n.set_language("pl")
    try:
        for level in ("full", "tiered", "confirm"):
            key = f"autonomy.{level}"
            assert key in i18n.STRINGS, f"brak tekstu dla {level}"
            word = i18n.t(key)
            assert word != level.upper(), f"{level} pokazuje się po angielsku"
            assert word.isupper() or " " in word
    finally:
        i18n.set_language("pl")


def test_a_failed_tool_result_is_not_marked_green():
    """`tool_result` carries the verdict; a failure arrives as one too.

    The agent emits `tool_result` with `ok: False` when a tool errored. The
    tracker keyed the verdict off the event *name*, so every failed tool got a
    green tick — the one thing a status display must never do is report a
    failure as a success.
    """
    tracker = _tracker()["StepTracker"]()
    tracker.handle({"kind": "tool_call", "tool": "disk_report", "args": {}})
    finished = tracker.handle({"kind": "tool_result", "tool": "disk_report", "ok": False})
    assert finished is not None
    assert finished.ok is False, "a failed tool was marked finished-and-fine"


def test_a_successful_tool_result_is_green():
    tracker = _tracker()["StepTracker"]()
    tracker.handle({"kind": "tool_call", "tool": "system_info", "args": {}})
    finished = tracker.handle({"kind": "tool_result", "tool": "system_info", "ok": True})
    assert finished.ok is True


def test_the_step_card_shows_what_the_tool_returned():
    """Arguments alone answer "what did it try", never "what did it get"."""
    Step = _tracker()["Step"]
    step = Step(name="disk_report", args={"path": "C:/"})
    step.ok, step.finished, step.result = True, step.started + 0.2, "cache 2.1 GB"
    card = step.to_html()
    assert "cache 2.1 GB" in card, "the card hid the tool's answer"
    assert "disk_report" in card and "200 ms" in card


def test_updating_a_step_replaces_its_card_instead_of_adding_a_second():
    """A tool that ran once must leave one card, not a stuck one and a twin.

    Two attempts did this by editing the document in place, and both failed for
    the same reason: a card is an HTML table, and Qt lays a table out as
    several blocks, so a block number is not an address for it. The transcript
    now keeps its pieces in a list and re-renders.
    """
    source = (GUI / "widgets.py").read_text(encoding="utf-8")
    body = source.split("def update_step", 1)[1].split("\n    def ", 1)[0]
    assert "self._pieces[index] = (\"step\", step)" in body, (
        "update_step does not replace the stored piece"
    )
    assert "QTextCursor" not in body, (
        "editing the document in place splits a table card — the bug this replaced"
    )
    container = source.split("class Transcript", 1)[1].split("\ndef ", 1)[0]
    assert "self._pieces" in container and "def _render" in container


def test_the_step_card_times_the_tool_from_the_agents_own_clock():
    """Two clocks in one window is two stories about the same tool.

    The agent already stamps every event with `t` — seconds since the turn
    began. Ignoring it and timing between two Qt slots gave cards reading
    "0 ms" beside a trace line reading 210 ms, for the same call.
    """
    tracker = _tracker()["StepTracker"]()
    tracker.handle({"kind": "tool_call", "tool": "disk_report", "t": 0.12, "args": {}})
    finished = tracker.handle({"kind": "tool_result", "tool": "disk_report",
                               "t": 0.30, "ok": True})
    assert finished is not None
    assert abs(finished.duration - 0.18) < 1e-6, (
        f"karta liczy własny czas ({finished.duration}) zamiast t z eventu"
    )


def test_the_trace_timestamps_from_the_event_not_from_itself():
    source = (GUI / "widgets.py").read_text(encoding="utf-8")
    body = source.split("def add_event", 1)[1].split("\ndef ", 1)[0]
    assert 'event.get("t")' in body, (
        "the trace times events with its own clock, so it disagrees with the cards"
    )


def test_the_orb_caption_follows_the_orb_whichever_way_it_is_set():
    """The first screenshot of this feature showed an amber orb captioned
    "ready". The readout listened only to its own `set_state`, so anything
    that set the orb directly left the caption a state behind. The orb now
    announces its own change and the caption follows it."""
    source = (GUI / "hud.py").read_text(encoding="utf-8")
    orb = source.split("class StateOrb", 1)[1].split("\ndef _orb_texts", 1)[0]
    assert "changed = pyqtSignal" in orb, "the orb announces nothing"
    assert "self.changed.emit(state)" in orb, "the change is never emitted"
    readout = source.split("class OrbReadout", 1)[1]
    assert "self.orb.changed.connect" in readout, (
        "the caption does not listen to the orb, so it can drift out of date"
    )


def test_the_orb_and_the_counter_react_to_the_event_the_agent_sends():
    """`tool_call` is the event; `tool` is one the window invented.

    The orb's "acting" branch and the counter were keyed on `tool`, which the
    tool-calling loop never emits — so the orb never went amber for a real
    turn and the header counted zero events over a trace full of them.
    """
    source = (GUI / "app.py").read_text(encoding="utf-8")
    body = source.split("def _on_event", 1)[1].split("\n    def ", 1)[0]
    assert '"tool_call"' in body, "the acting branch ignores the event the agent emits"
    assert "counter.bump()" in body


def test_a_dialog_is_not_left_in_the_platforms_grey():
    """The settings screen opened as a grey frame around a dark body.

    Nothing in the code was wrong; the palette simply had no rule for
    QDialog, so Qt filled the window with its own colour. A dialog is a window
    of this program and must look like one.
    """
    source = (GUI / "theme.py").read_text(encoding="utf-8")
    assert "QDialog {{" in source or "QDialog {" in source, (
        "no QDialog rule: every dialog will open in the platform's grey"
    )


def test_the_card_background_follows_the_outcome():
    """Three outcomes, three backgrounds. A tick and a 2 px stripe are not
    enough to tell a failure from a success while scanning a transcript."""
    Step = _tracker()["Step"]
    theme = _tracker()["theme"]

    running = Step(name="a")
    done = Step(name="b")
    done.ok = True
    failed = Step(name="c")
    failed.ok = False

    assert theme.CARD_RUNNING in running.to_html()
    assert theme.CARD_OK in done.to_html()
    assert theme.CARD_FAILED in failed.to_html()
    backgrounds = {running.to_html(), done.to_html(), failed.to_html()}
    assert len(backgrounds) == 3, "two outcomes share a card background"


def test_the_full_result_is_reachable_and_not_truncated():
    """The card keeps 90 characters of an answer; the answer is often longer.

    A tool that returned a hundred files looked identical to one that returned
    ninety-five, and there was no way to see the rest — the window dropped it.
    `detail_html()` carries the whole thing, and the arguments beside it, because
    "which path did it try" is half of every diagnosis.
    """
    Step = _tracker()["Step"]

    long_listing = ", ".join(f"file{i}.txt" for i in range(60))
    step = Step(name="file_search")
    step.args = {"root": "/home/x", "extension": "txt"}
    step.ok = True
    step.result = long_listing

    card = step.to_html()
    detail = step.detail_html()

    assert len(card) < len(detail), "the detail view is not longer than the card"
    assert long_listing not in card, "the card was supposed to truncate"
    assert long_listing in detail, "the full result is not reachable"
    assert "/home/x" in detail, "the arguments are missing from the detail view"
    assert "txt" in detail


def test_the_detail_view_escapes_html():
    """Tool output is text from the outside world and is rendered as HTML here.

    A result containing `<b>` must appear as those characters, not as markup:
    the transcript is a QTextEdit and would happily obey it.
    """
    Step = _tracker()["Step"]

    step = Step(name="file_read")
    step.ok = False
    step.result = '<script>alert("x")</script> & <b>bold</b>'

    detail = step.detail_html()
    assert "&lt;script&gt;" in detail
    assert "<script>" not in detail
    assert "&amp;" in detail


def test_a_failure_and_a_success_are_distinguishable_in_the_detail_view():
    Step = _tracker()["Step"]
    theme = _tracker()["theme"]

    ok = Step(name="a")
    ok.ok = True
    ok.result = "fine"
    bad = Step(name="b")
    bad.ok = False
    bad.result = "boom"

    assert theme.RED in bad.detail_html()
    assert theme.CARD_FAILED in bad.detail_html(), "a failed detail view is not tinted"
    assert theme.CARD_FAILED not in ok.detail_html()


def test_the_transcript_can_show_and_hide_every_detail_at_once():
    """A per-card toggle would need a hit test against table blocks, which Qt
    splits across several. One switch cannot land on the wrong card."""
    source = _voice_bar_source()
    assert "def set_details_visible(" in source
    assert "self._show_all_details" in source
    render = re.search(r"def _render\(self\)(.*?)\n    def ", source, re.S)
    assert render, "_render is gone"
    assert "detail_html()" in render.group(1), "the expanded detail is never rendered"


# ── the voice bar: the states a person has to be able to tell apart ───
def _voice_bar_source():
    return (GUI / "widgets.py").read_text(encoding="utf-8")


def test_the_voice_bar_is_added_to_the_input_row():
    """A bar built and never added would record nothing, silently."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    assert "self.voice = VoiceBar(" in source, "the input row has no voice bar"
    assert re.search(r"row\.addWidget\(\s*self\.voice\b", source), (
        "the voice bar is constructed but not placed next to the input"
    )


def test_every_voice_state_has_its_own_label_and_colour_rule():
    """Four states, four labels, four rules.

    The failure this guards against is the one that matters in use: a mic that
    looks exactly like an idle mic while it is recording. Both the label and the
    stylesheet have to differ, and a missing rule means the platform colour —
    the same trap that left a white combo box in a dark dialog.
    """
    widgets = _voice_bar_source()
    theme_source = (GUI / "theme.py").read_text(encoding="utf-8")

    for state in ("idle", "recording", "thinking", "talking"):
        assert f'"voice.mic.{state}"' in widgets, f"no label for state {state}"
    labels = re.findall(r'"(idle|recording|thinking|talking)": t\("voice\.mic\.', widgets)
    assert sorted(labels) == ["idle", "recording", "talking", "thinking"], (
        f"the state map covers {labels}, so some state shows the wrong label"
    )

    # idle uses the base rule; the other three each need their own selector.
    for state in ("recording", "thinking", "talking"):
        assert f'#micButton[state="{state}"]' in theme_source, (
            f"no stylesheet rule for the {state} state — the button will fall "
            "back to the platform colour"
        )


def test_the_voice_i18n_keys_are_used_as_literals():
    """A key built with an f-string is invisible to the orphan test; this is
    the standing rule for every string in this window."""
    widgets = _voice_bar_source()
    source_app = (GUI / "app.py").read_text(encoding="utf-8")
    both = widgets + source_app
    assert 't("voice.mic.idle")' in widgets
    assert re.search(r't\(f"voice\.', both) is None, (
        "a voice key is interpolated, so the orphan check cannot see it"
    )


def test_speaking_is_stopped_when_the_user_turns_it_off():
    """Turning the toggle off while a reply is being read must stop the audio,
    not just silence future replies."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    match = re.search(r"def _set_speak_mode\(self, on: bool\) -> None:(.*?)\n    def ", source, re.S)
    assert match, "_set_speak_mode is gone, so nothing stops a reply mid-sentence"
    body = match.group(1)
    assert "self.speaker.stop()" in body, "turning read-aloud off leaves the current reply playing"


def test_a_transcript_lands_in_the_input_and_is_not_sent_automatically():
    """Speech recognition mishears names. Putting the text into the input lets
    a person fix one word; calling `_send` here would send the mistake."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    match = re.search(r"def _on_transcribed\(self, result: Any\) -> None:(.*?)\n    def ", source, re.S)
    assert match, "_on_transcribed is gone"
    body = match.group(1)
    assert "self.input.setText(text)" in body
    assert "self._send(" not in body, "the transcript is sent without a chance to correct it"


# ── the window's voice contract ───────────────────────────────────────
def test_every_voice_method_the_window_calls_really_exists():
    """The window is not importable without Qt, so a missing method on the voice
    objects only showed up when the screenshot job built the window:

        AttributeError: 'TextToSpeech' object has no attribute 'available'

    `Transcriber` had one and `TextToSpeech` did not. This reads the attribute
    chain out of `app.py` and checks each one against the real classes, so the
    next one is caught by the suite instead of by a red CI run.
    """
    import ast

    from ultron.voice import Microphone, SpeakStream, TextToSpeech, Transcriber

    owners = {
        "microphone": Microphone,
        "transcriber": Transcriber,
        "tts": TextToSpeech,
        "speaker": SpeakStream,
    }
    tree = ast.parse((GUI / "app.py").read_text(encoding="utf-8"))
    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        inner = node.value
        if not isinstance(inner, ast.Attribute) or inner.attr not in owners:
            continue
        if not isinstance(inner.value, ast.Name) or inner.value.id != "self":
            continue
        cls = owners[inner.attr]
        members = set(dir(cls))
        if isinstance(members, type(None)):  # pragma: no cover — defensive
            continue
        if node.attr in members:
            checked += 1
            continue
        # Methods defined on the class are listed; instance attributes set in
        # __init__ are not, so check the instance too before failing.
        instance = cls()
        assert hasattr(instance, node.attr), (
            f"`self.{inner.attr}.{node.attr}` does not exist on {cls.__name__}: "
            "the window will crash when it reaches that line"
        )
        checked += 1
    assert checked >= 8, f"only {checked} voice attributes were checked — the scan found too few"


def test_speaking_starts_one_timer_and_reuses_it():
    """Every spoken reply built a new QTimer and left it on the window.

    After twenty replies there were twenty timers ticking every 300 ms, each one
    still calling `_watch_speaking`. The leak is invisible in a screenshot and
    invisible in a single turn; it shows up as a window that gets slower the
    longer the conversation runs. A timer is a resource, so it is created once
    and started on demand.
    """
    source = (GUI / "app.py").read_text(encoding="utf-8")
    match = re.search(r"def _speak\(self, text: str\) -> None:(.*?)\n    def ", source, re.S)
    assert match, "_speak is gone"
    body = match.group(1)
    assert "QTimer(self)" not in body, (
        "a new QTimer is created on every reply; it is never deleted"
    )
    assert "self._voice_timer.start()" in body, "the existing timer is not started"



# ── the spectrum bar ──────────────────────────────────────────────────
def test_the_spectrum_bar_accepts_short_and_long_frames_without_index_errors():
    """A frame with fewer levels than bars must pad, not raise.

    The first block of a recording is shorter than the meter has bars, and a
    paint callback that throws leaves the header half-drawn. `set_levels` lives
    in `hud.py`; reading `widgets.py` for it found nothing and the test failed
    for the wrong reason before this was fixed.
    """
    source = (GUI / "hud.py").read_text(encoding="utf-8")
    match = re.search(r"def set_levels\(self[^)]*\)[^:]*:(.*?)\n    def ", source, re.S)
    assert match, "set_levels is gone"
    body = match.group(1)
    assert "self.BARS - len(levels)" in body, "a short frame is not padded"
    assert "levels[: self.BARS]" in body, "a long frame is not cut"
    assert "max(0.0, min(1.0" in body, "levels are not clamped to 0..1"


def test_the_spectrum_bar_is_zero_when_nothing_is_recording():
    """A meter that moves with no input is decoration pretending to be a
    measurement. It resets when the clip ends."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    match = re.search(r"def _on_recorded\(self, result: Any\)(.*?)\n    def ", source, re.S)
    assert match, "_on_recorded is gone"
    body = match.group(1)
    assert "self.spectrum.reset()" in body, "the meter keeps its last frame after the clip"
    assert "_meter_timer.stop()" in body, "the meter timer keeps polling the microphone"


def test_the_meter_reads_the_microphone_and_not_the_recording_result():
    """`record()` returns when the speaker stops — far too late for a bar."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    match = re.search(r"def _feed_meter\(self\)(.*?)\n    def ", source, re.S)
    assert match, "_feed_meter is gone"
    assert "latest_pcm()" in match.group(1), (
        "the meter does not read the live block, so it cannot move while recording"
    )


def test_the_spectrum_bar_is_in_the_header():
    source = (GUI / "app.py").read_text(encoding="utf-8")
    assert re.search(r"header\.addWidget\(\s*self\.spectrum\b", source), (
        "the meter is built but not placed in the header"
    )


def test_every_widget_kind_used_in_the_window_has_a_stylesheet_rule():
    """The same bug four times: a widget with no rule takes the platform colour.

    A grey dialog, a white scroll area, a white combo box, a bright scrollbar, and
    then thirteen nearly-black permission labels on a dark panel. Each was found
    by looking at a screenshot after shipping it. The rule is mechanical, so a
    test can hold it: if the window builds a widget type, the theme must say what
    it looks like.
    """
    widgets_source = (GUI / "widgets.py").read_text(encoding="utf-8")
    app_source = (GUI / "app.py").read_text(encoding="utf-8")
    theme_source = (GUI / "theme.py").read_text(encoding="utf-8")

    # Any selector that names the type counts: `QLineEdit#input`,
    # `QScrollArea > QWidget > QWidget`, `QTextEdit#transcript`. An earlier
    # version only matched a line that *starts* with the type and reported four
    # false positives — a test that cries wolf gets deleted, not obeyed.
    styled = set(re.findall(r"\b(Q\w+)[\s,{:#>]", theme_source))

    # The types that paint their own background or their own text and therefore
    # need a colour from the theme. Layouts and containers do not.
    need_a_rule = {
        "QComboBox", "QLineEdit", "QTextEdit", "QCheckBox", "QPushButton",
        "QListWidget", "QScrollArea", "QScrollBar", "QProgressBar", "QDialog",
        "QTabWidget", "QTabBar",
    }
    used = {name for name in need_a_rule if name in widgets_source or name in app_source}
    missing = sorted(used - styled)
    assert not missing, (
        f"these widget types are built but have no stylesheet rule: {missing} — "
        "they will take the platform colour, which is how a white combo box ended "
        "up in a dark dialog"
    )


def test_every_named_text_widget_has_a_rule_for_that_name():
    """A type can have a rule and an instance still be unstyled.

    `QTextEdit#transcript` and `QTextEdit#trace` are styled; the documents tab
    added a third QTextEdit under the name `docBody`, so it inherited nothing and
    rendered as a white box in a dark window. The widget-type check passed —
    QTextEdit has a rule — which is exactly why this one asks about names.
    """
    widgets_source = (GUI / "widgets.py").read_text(encoding="utf-8")
    app_source = (GUI / "app.py").read_text(encoding="utf-8")
    theme_source = (GUI / "theme.py").read_text(encoding="utf-8")

    # Widgets that paint their own background or text colour, and the names they
    # are given. A QLabel with a stylesheet set in code is exempt: it carries its
    # colour with it.
    painter_types = ("QTextEdit", "QLineEdit", "QListWidget", "QComboBox", "QPushButton")
    named = []
    for source in (widgets_source, app_source):
        for match in re.finditer(
            r"(\w+) = (QTextEdit|QLineEdit|QListWidget|QComboBox|QPushButton)\(\)(.*?)\n(.*?)setObjectName\(\"([\w-]+)\"\)",
            source,
            re.S,
        ):
            named.append((match.group(2), match.group(5)))

    assert named, "no named painter widgets found — the scan is broken"
    missing = []
    for widget_type, name in named:
        # A rule either names this object (`#docBody`) or covers every instance
        # of the type without a name selector (a bare `QLineEdit { ... }`).
        if f"#{name}" in theme_source:
            continue
        bare = re.search(rf"^{widget_type}\s*\{{", theme_source, re.M)
        if bare:
            continue
        missing.append(f"{widget_type}#{name}")
    assert not missing, (
        f"these widgets are named but have no rule for that name: {missing} — "
        "they take the platform colour, which is how a white text box ended up "
        "in the documents tab"
    )


def test_a_failed_reply_is_reported_and_turns_the_toggle_off():
    """Silence with the toggle still on is the failure this guards.

    On a machine where edge-tts cannot reach its host, every sentence threw and
    the stream swallowed it: `spoken == 0`, no message, the toggle still reading
    "read aloud: on". The next answer would fail identically and the person would
    blame their speakers.
    """
    source = (GUI / "app.py").read_text(encoding="utf-8")
    match = re.search(r"def _watch_speaking\(self\)(.*?)\n    def ", source, re.S)
    assert match, "_watch_speaking is gone"
    body = match.group(1)
    assert "last_error" in body, "the stream's error is never read"
    assert "set_speaking(False)" in body, "the toggle stays on after speech failed"
    assert "set_speak_available(False" in body, "the button stays usable after failing"
    assert "add_system(" in body, "nothing is written to the transcript to explain"


def test_the_stream_keeps_the_first_error():
    from ultron.voice import SpeakStream

    def broken(_text):
        raise RuntimeError("no route to the voice host")

    stream = SpeakStream(synth=broken)
    stream.start("pierwsze zdanie. drugie zdanie.")
    stream.wait(timeout=2.0)

    assert stream.last_error, "the failure was swallowed"
    assert "no route" in stream.last_error
    assert stream.spoken == 0


def test_a_working_stream_reports_no_error():
    from ultron.voice import SpeakStream

    stream = SpeakStream(synth=lambda _text: iter([b"a" * 10]))
    stream.start("zdanie.")
    stream.wait(timeout=2.0)

    assert stream.spoken == 10
    assert stream.last_error == ""
