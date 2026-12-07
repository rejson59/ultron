"""The dashboard's scale: a navigation that is also a measurement.

Brahma's HUD shows glowing rings and a waveform. A waveform that is not driven
by audio is decoration, and decoration that looks like data is the thing to
avoid. This one is driven by the tool names the server actually exposes and the
call counts it actually recorded — so an empty instrument is information, and a
bar that is missing would be a tool the interface forgot it had.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

DASHBOARD = Path(__file__).resolve().parents[1] / "src" / "ultron" / "web" / "dashboard.html"


@pytest.fixture(scope="module")
def service():
    from ultron.api import UltronService

    return UltronService()


# ── the data the scale draws ──────────────────────────────────────────
def test_the_status_endpoint_lists_every_tool_the_agent_has(service):
    """One source of truth. If the scale drew a hand-written list, a new tool
    would be invisible until somebody remembered to add it."""
    status = service.status()
    assert status["tools"] == sorted(service.ultron.agent.tool_names())
    assert len(status["tools"]) > 30


def test_the_tool_list_matches_what_the_model_is_offered(service):
    """The dashboard and the prompt must not disagree about what exists."""
    declared = {t["function"]["name"] for t in service.ultron.agent._build_tools()}
    assert set(service.status()["tools"]) == declared


def test_tool_calls_start_empty_because_nothing_has_run(service):
    assert service.status()["tool_calls"] == {}


def test_a_tool_call_is_counted_from_the_event_stream(service):
    service._count_tools([
        {"kind": "tool", "tool": "ultron_weather"},
        {"kind": "tool", "tool": "ultron_weather"},
        {"kind": "tool", "tool": "ultron_calendar"},
        {"kind": "text", "text": "gotowe"},
    ])
    counts = service.status()["tool_calls"]
    assert counts["ultron_weather"] == 2
    assert counts["ultron_calendar"] == 1
    service._tool_calls.clear()


def test_a_malformed_event_does_not_crash_the_tally(service):
    """Events come from model output. A dict without `tool` must be ignored, not
    a KeyError inside a request thread."""
    service._count_tools([{"kind": "tool"}, None, "nonsense", {"kind": "tool", "tool": ""}])
    assert service.status()["tool_calls"] == {}


# ── the drawing itself ────────────────────────────────────────────────
def test_the_dashboard_has_a_scale_element():
    html = DASHBOARD.read_text(encoding="utf-8")
    assert 'id="scale-track"' in html
    assert ".scale-bar" in html


def test_the_scale_draws_views_first_so_it_works_as_a_menu():
    html = DASHBOARD.read_text(encoding="utf-8")
    # VIEWS is defined before the tools loop inside drawScale.
    body = html.split("function drawScale", 1)[1].split("function ", 1)[0]
    assert body.index("VIEWS.forEach") < body.index("tools.forEach")


def test_a_tool_that_never_ran_still_gets_a_mark():
    """The floor of 8% is deliberate: absence of a mark would read as absence
    of a tool. A short bar says 'this exists and is idle'."""
    html = DASHBOARD.read_text(encoding="utf-8")
    assert '"8%"' in html


def test_the_scale_names_a_bar_on_hover_rather_than_guessing():
    html = DASHBOARD.read_text(encoding="utf-8")
    body = html.split("function drawScale", 1)[1].split("function ", 1)[0]
    assert "aria-label" in body
    assert "createElement(\"b\")" in body


def test_clicking_a_view_bar_switches_the_view():
    html = DASHBOARD.read_text(encoding="utf-8")
    body = html.split("function drawScale", 1)[1].split("function ", 1)[0]
    assert 'querySelector(\'.tab[data-view=' in body
    assert ".click()" in body


def test_the_scale_does_not_invent_activity():
    """No random numbers, no simulated traffic. The height comes from a count
    the server reported or it stays at the floor."""
    html = DASHBOARD.read_text(encoding="utf-8")
    body = html.split("function drawScale", 1)[1].split("function ", 1)[0]
    assert "Math.random" not in body
    assert "counts[name]" in body


def test_the_dashboard_script_parses_as_javascript():
    """A syntax error in this file is a blank page with no console in view."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed here")
    html = DASHBOARD.read_text(encoding="utf-8")
    scripts = re.findall(r"<script>([\s\S]*?)</script>", html)
    assert scripts
    for index, script in enumerate(scripts):
        probe = Path(__file__).resolve().parent / f"_probe_{index}.js"
        probe.write_text(script, encoding="utf-8")
        try:
            completed = subprocess.run([node, "--check", str(probe)],
                                       capture_output=True, text=True, timeout=30)
        finally:
            probe.unlink(missing_ok=True)
        assert completed.returncode == 0, completed.stderr[-600:]


def test_the_scale_is_reachable_by_keyboard():
    """A menu that only works with a mouse is a menu half the users cannot use."""
    css = (DASHBOARD.parent / "dashboard.html").read_text(encoding="utf-8")
    assert ":focus-visible" in css


def test_the_scale_data_survives_json_round_trip(service):
    """It is sent over HTTP, so it has to be plain data, not a set or a callable."""
    status = service.status()
    round_tripped = json.loads(json.dumps(status["tools"]))
    assert round_tripped == status["tools"]
