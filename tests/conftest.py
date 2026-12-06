"""Shared fixtures: an isolated Ultron home per test."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Point every state path at a temp dir so tests never touch the repo."""
    home = tmp_path / "ultron_home"
    home.mkdir()
    monkeypatch.setenv("ULTRON_HOME", str(home))
    from ultron import paths

    monkeypatch.setattr(paths, "ultron_home", lambda: home)
    yield home


@pytest.fixture
def sample_skill_source() -> str:
    return (
        "def execute(**kwargs):\n"
        "    text = kwargs.get('text') or ''\n"
        "    return {'words': len(text.split())}\n"
    )


# ── guard: a fake Qt must never outlive the test that installed it ────────
# `test_attention_bar` runs the real AttentionBar against a stand-in Qt, which
# means writing fake modules into sys.modules. If one survives, the next import
# of `ultron.gui.app` meets a `PyQt6` without `QTimer` and raises *during
# collection* — before pytest prints a single test name. On Windows, where Qt
# actually loads, that looked like a hung job rather than a failing test, and
# the only clue was "pytest wypisał ANI JEDNEGO wyniku".
#
# This turns that into a named failure in the file that caused it.
@pytest.fixture(autouse=True)
def no_leaked_qt_stand_in():
    def fake_pyqt() -> list[str]:
        leaked = []
        for name, module in list(sys.modules.items()):
            if not name.startswith("PyQt6"):
                continue
            # Real Qt modules have a __file__; the stand-ins are built with
            # types.ModuleType and carry none.
            if getattr(module, "__file__", None) is None:
                leaked.append(name)
        return leaked

    yield
    leaked = fake_pyqt()
    assert not leaked, (
        "a stand-in Qt is still in sys.modules: "
        f"{sorted(leaked)} — it will break the next import, possibly during collection"
    )
