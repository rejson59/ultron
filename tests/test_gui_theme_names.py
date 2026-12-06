"""Every `theme.NAME` the GUI uses must exist in the theme.

This exists because of a bug that no test could see: `widgets.py` asked for
`theme.YELLOW`, and the theme defines `AMBER`. The attention bar therefore
raised ``AttributeError`` for every "warning" observation — disk pressure,
low battery, high memory — which is to say it failed exactly when it had
something to say. Silence looked like "nothing to report".

The bug was invisible for a month because all eleven GUI tests were skipping
(PyQt6 was not in the dev extra, and the Linux runner had no X libraries). The
GUI suite now runs, but this check is deliberately Qt-free: it reads the source
and the theme module, so it catches the whole class of mistake even on a
machine that cannot load Qt at all.
"""

from __future__ import annotations

import ast
from pathlib import Path

GUI_DIR = Path(__file__).resolve().parents[1] / "src" / "ultron" / "gui"


def _theme_names() -> set[str]:
    """Everything public the theme exposes — constants *and* helpers.

    `event_colour` is a function, not a constant, and a check that only accepted
    upper-case names would report a correct call as a missing attribute. The
    question is "does this name exist", not "is it spelled in capitals".
    """
    from ultron.gui import theme

    names = {name for name in dir(theme) if not name.startswith("_")}
    # Imported modules (re, typing) are not part of the palette API.
    return {name for name in names if not name.islower() or callable(getattr(theme, name))}


def _referenced_names() -> dict[str, set[str]]:
    """`theme.SOMETHING` occurrences per file, parsed rather than grepped.

    A grep would also match the docstring above and the word "theme" in prose.
    Parsing the AST gives the attribute accesses and nothing else.
    """
    found: dict[str, set[str]] = {}
    for path in sorted(GUI_DIR.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        names: set[str] = set()
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "theme"
            ):
                names.add(node.attr)
        if names:
            found[path.name] = names
    return found


def test_every_theme_attribute_used_by_the_gui_exists():
    defined = _theme_names()
    referenced = _referenced_names()
    assert referenced, "the scan found no theme usage at all — it is looking in the wrong place"

    missing: dict[str, list[str]] = {}
    for filename, names in referenced.items():
        unknown = sorted(names - defined)
        if unknown:
            missing[filename] = unknown

    assert not missing, (
        "the GUI asks the theme for names it does not define: "
        + "; ".join(f"{f}: {names}" for f, names in missing.items())
        + f". Defined: {sorted(defined)}"
    )


def test_the_specific_name_that_broke_the_attention_bar():
    """A one-line regression pin, so the story is readable in the failure."""
    from ultron.gui import theme

    assert not hasattr(theme, "YELLOW"), (
        "theme.YELLOW does not exist; if it is added, this test's history is wrong"
    )
    assert hasattr(theme, "AMBER"), "the warning colour is AMBER"
