"""Event colours, checked without Qt.

A skipped test is not a test. The GUI module skips itself when PyQt6 is absent,
which on a headless machine is always — so the colour table had no way of being
checked there, and every new event kind silently rendered grey.
"""

from __future__ import annotations

import ast
from pathlib import Path


def test_every_kind_the_agent_emits_has_a_colour():
    """The trace falls back to MUTED for unknown kinds, which looks like noise.

    The kinds are read out of the agent's source rather than a hand-kept list:
    a new note() in the agent must fail here, not silently render grey.
    """
    from ultron.gui import theme

    source = Path(__file__).resolve().parent.parent / "src" / "ultron" / "agent.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))

    kinds = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "note":
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                kinds.add(node.args[0].value)

    assert kinds, "no note() calls found; the scan is broken"

    # MUTED is a legitimate, deliberate choice — "this event is not important"
    # — so membership in the table is what is checked, not the value. Treating
    # the fallback colour as "missing" made the test demand a colour for
    # `route_fallthrough`, which is *about* being quiet.
    missing = sorted(k for k in kinds if k not in theme.EVENT_COLOURS)
    assert not missing, f"no colour for: {missing}"


def test_an_unknown_kind_falls_back_rather_than_raising():
    """The trace must never crash on an event kind from a newer agent."""
    from ultron.gui import theme

    assert theme.event_colour("something-invented-later") == theme.MUTED
