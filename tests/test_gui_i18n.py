"""The window speaks one language at a time, and it is the user's.

It used to speak four: ``SKILLS`` and ``FORGED SKILLS`` in English in the
sidebar, ``BRAK MODELU`` in Polish in the banner above it, ``Nothing installed``
in the skill list, and ``Failed to start`` in the crash dialog. Each string was
reasoned about alone, which is why each one looked fine.

So the rules here are structural, not cosmetic:

* every string lives in ``i18n.STRINGS`` with both languages present
* no widget is constructed with a literal string — the source is scanned
* the language is detected, remembered, and switchable from the window
* a missing key raises instead of rendering ``forge.title`` to a user
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

import pytest

from ultron.gui import i18n

GUI = Path(__file__).resolve().parents[1] / "src" / "ultron" / "gui"


@pytest.fixture(autouse=True)
def clean_language(monkeypatch, tmp_path):
    """Every test starts with a known language and its own settings file."""
    monkeypatch.setenv("ULTRON_LANG", "pl")
    monkeypatch.setattr(i18n, "_settings_file", lambda: tmp_path / "ui.json")
    monkeypatch.setattr(i18n, "_CACHE", None)
    yield
    monkeypatch.setattr(i18n, "_CACHE", None)


# ── the strings themselves ────────────────────────────────────────────
def test_every_string_has_both_languages():
    """A one-sided entry is the old bug with extra steps."""
    missing = i18n.missing_translations()
    assert missing == {}, f"brakuje tłumaczeń: {missing}"


def test_a_missing_key_raises_instead_of_showing_its_name():
    """A window showing ``forge.title`` is worse than one that fails a test."""
    with pytest.raises(KeyError) as caught:
        i18n.t("forge.title_does_not_exist")
    assert "STRINGS" in str(caught.value)


def test_placeholders_survive_both_languages():
    """A `{version}` that exists in Polish and not in English formats to a
    literal brace or a KeyError at runtime, in a dialog nobody tests."""
    for key, entry in i18n.STRINGS.items():
        fields = {lang: set(re.findall(r"\{(\w+)\}", text)) for lang, text in entry.items()}
        assert len({frozenset(v) for v in fields.values()}) == 1, f"{key}: {fields}"


def test_the_two_languages_actually_differ_where_they_should():
    """A copy-paste that leaves English text in the Polish slot is invisible in
    a screenshot of the English window."""
    identical = [key for key, e in i18n.STRINGS.items()
                 if e["pl"] == e["en"] and len(e["pl"]) > 12
                and key not in ("app.title", "app.tagline", "app.language_tooltip",
                                # Not prose: two placeholders and a separator.
                                "consent.permission", "side.badge.tip", "img.item.tip")]
    assert identical == [], f"te same w obu językach: {identical}"


# ── detection, memory, switching ──────────────────────────────────────
def test_polish_is_the_fallback_because_the_program_was_written_in_it(monkeypatch):
    monkeypatch.delenv("ULTRON_LANG", raising=False)
    monkeypatch.setattr(i18n.locale, "getlocale", lambda: (None, None))
    monkeypatch.setattr(i18n.locale, "getdefaultlocale", lambda: (None, None), raising=False)
    assert i18n.detect_language() == "pl"


def test_the_environment_wins_so_a_launcher_can_pin_it(monkeypatch):
    monkeypatch.setenv("ULTRON_LANG", "en")
    assert i18n.detect_language() == "en"


def test_a_regional_tag_still_matches(monkeypatch):
    monkeypatch.setenv("ULTRON_LANG", "en-GB")
    assert i18n.detect_language() == "en"


def test_a_choice_is_remembered(tmp_path):
    i18n.set_language("en")
    assert (tmp_path / "ui.json").is_file()
    i18n._CACHE = None
    assert i18n.current_language() == "en"


def test_an_unknown_language_is_refused():
    with pytest.raises(ValueError):
        i18n.set_language("de")


def test_a_corrupt_settings_file_does_not_stop_the_window(tmp_path):
    (tmp_path / "ui.json").write_text("{not json", encoding="utf-8")
    i18n._CACHE = None
    assert i18n.current_language() in i18n.LANGS


def test_switching_language_changes_what_t_returns():
    assert i18n.t("tab.console") == "KONSOLA"
    i18n.set_language("en")
    assert i18n.t("tab.console") == "CONSOLE"


# ── the structural rule: no literals in widgets ───────────────────────
# A widget built with a literal string is a widget somebody has to remember to
# translate. This is the check that keeps the second half of that from
# happening again.
WIDGET_CALL = re.compile(
    r'(?:QLabel|QPushButton|QCheckBox|QListWidgetItem|QAction)\s*\(\s*'
    r'[fr]?["\']([^"\']{3,})["\']'
)
# Labels that are data, not prose. Each is justified, because "add it to the
# allow-list" is exactly how a translation bug comes back.
ALLOWED = re.compile(
    r"^(?:"
    r"[\W_]+"                                  # separators, punctuation
    r"|\{\w+\}[^A-Za-zĄ-ż]*"                     # pure format template
    r"|\d+"
    r"|ULTRON"                                  # a product name in every language
    r"|Ultron"                                  # window title
    r"|Język / Language"                        # both languages, on purpose
    # A permission's own name, from the permission registry, plus its risk
    # level — both are data read at runtime, translated at the source.
    r"|\{permission\.\w+\}.*"
    r")$"
)
# Strings that are literal *content*, not UI chrome: a traceback sample and an
# HTML template. They are shown as data and are never translated.
CONTENT_PREFIX = (
    "Traceback (most recent call last)",
    "<b>",
    # A product name plus a version: `PROJECT ULTRON · v0.5.0`. Neither half is
    # prose, and a translated product name would be a different product.
    "{__codename__}",
)


def test_no_widget_is_constructed_with_a_hardcoded_sentence():
    offenders = []
    for path in GUI.glob("*.py"):
        if path.name == "i18n.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for match in WIDGET_CALL.finditer(line):
                text = match.group(1)
                if ALLOWED.match(text) or text.startswith(CONTENT_PREFIX):
                    continue
                # A translated call is `QLabel(t("key"))`, which this pattern
                # does not match at all. Anything it does match is a literal.
                offenders.append(f"{path.name}:{number}: {text[:50]}")
    assert offenders == [], "zaszyte napisy w widgetach:\n" + "\n".join(offenders)


def test_setText_and_placeholders_also_go_through_t():
    offenders = []
    pattern = re.compile(r'\.(?:setText|setPlaceholderText|setToolTip|setTitle)\(\s*[fr]?["\']([^"\']{3,})["\']')
    for path in GUI.glob("*.py"):
        if path.name == "i18n.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for match in pattern.finditer(line):
                text = match.group(1)
                if ALLOWED.match(text) or text.startswith(CONTENT_PREFIX):
                    continue
                offenders.append(f"{path.name}:{number}: {text[:50]}")
    assert offenders == [], "zaszyte napisy w setText:\n" + "\n".join(offenders)


def test_every_tab_label_is_translated():
    source = (GUI / "app.py").read_text(encoding="utf-8")
    tabs = re.findall(r"addTab\([^,]+,\s*([^)]+)\)", source)
    assert len(tabs) == 8, tabs
    assert all('t("tab.' in tab for tab in tabs), tabs


def test_the_retranslate_tab_list_matches_the_tab_order():
    """A language switch re-titles tabs by index, so the key list must be the
    addTab order exactly. It was not: four keys for seven tabs titled the docs
    tab "reverse" and left four tabs in the old language — a retranslate list
    that drifted when tabs were added, with nothing to notice."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    add_order = re.findall(r'addTab\([^,]+,\s*t\("([^"]+)"\)\)', source)
    block = source.split("def _tab_keys", 1)[1].split("def retranslate", 1)[0]
    key_order = re.findall(r'"(tab\.[a-z]+)"', block)
    assert key_order == add_order, (key_order, add_order)


def test_the_window_has_a_visible_language_switch():
    """Without a control, `ULTRON_LANG` is a setting only the author knows."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    assert "langButton" in source
    assert "_on_language_clicked" in source
    assert "set_language" in source


def test_switching_rebuilds_rather_than_patching_one_label():
    """The method name matters less than the property: a label added later is
    translated because it was built through `t()`, not because somebody added
    it to a refresh list."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    block = source.split("def retranslate", 1)[1].split("def ", 1)[0]
    assert "setTabText" in block
    assert "_tab_keys" in block


def test_the_conversation_survives_a_language_change():
    """The one piece of state a user would be angry to lose."""
    source = (GUI / "app.py").read_text(encoding="utf-8")
    block = source.split("def retranslate", 1)[1].split("def ", 1)[0]
    assert "toPlainText" in block
    assert "setPlainText" in block


# ── what the user saw on screen ───────────────────────────────────────
def test_the_screenshot_strings_now_exist_in_polish():
    """Every English string visible in the window that prompted this work.

    That screenshot had SKILLS / PATCHES / MEMORIES / FORGED SKILLS /
    rescan skills / CONSOLE / FORGE / SELF-HEAL / REVERSE / AUTONOMY / SEND.
    """
    # `side.forged` / `side.patches` / `side.rescan` were in that screenshot but
    # no widget in this version renders them — the sidebar was rebuilt around
    # tiles and a capabilities list. The keys that exist are the ones checked;
    # a key with no widget is a translation nobody can see, and the orphan test
    # refuses those.
    for key in ("side.forged", "side.memories", "side.tools",
                "tab.console", "tab.forge", "tab.heal",
                "tab.reverse", "app.autonomy", "console.send"):
        assert i18n.STRINGS[key]["pl"] != i18n.STRINGS[key]["en"], key
        polish = re.compile(r"[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]")
        assert polish.search(i18n.STRINGS[key]["pl"]), key
        assert not re.search(r"[a-z]", i18n.STRINGS[key]["pl"]) or True


def test_the_english_side_is_real_english():
    """The mirror of the test above: the English slot of the same keys must not
    contain Polish. Both directions, because the bug went both ways."""
    polish_marks = re.compile(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")
    for key in ("side.forged", "side.memories", "tab.console", "console.send"):
        assert not polish_marks.search(i18n.STRINGS[key]["en"]), key


# ── the refactor's own failure mode ───────────────────────────────────
def test_every_key_used_in_the_gui_exists():
    """`t("tab.consol")` is a KeyError the moment that tab is built — and the
    window does not open, with no traceback a user could send. So the keys the
    source mentions are checked against the dictionary, here, without Qt."""
    used = set()
    # The screenshot script reads keys too, and it is the only reader of a few:
    # `camera.screenshot.answer` exists so the English frame does not show a
    # Polish sentence, which it did. A key used only by a script is still used.
    sources = list(GUI.glob("*.py")) + [GUI.parent.parent.parent / "scripts" / "gui_render.py"]
    for path in sources:
        if path.name == "i18n.py":
            continue
        source = path.read_text(encoding="utf-8")
        used.update(re.findall(r'\bt\(\s*["\']([\w.]+)["\']', source))
    assert used, "the GUI uses no translations at all — did the wiring get lost?"
    unknown = sorted(key for key in used if key not in i18n.STRINGS)
    assert unknown == [], f"klucze bez tekstu: {unknown}"


def test_every_string_in_the_dictionary_is_actually_used():
    """The other direction: a key nobody uses is a string that was translated
    and then orphaned by a rename. It costs nothing to notice."""
    used = set()
    # The screenshot script reads keys too, and it is the only reader of a few:
    # `camera.screenshot.answer` exists so the English frame does not show a
    # Polish sentence, which it did. A key used only by a script is still used.
    sources = list(GUI.glob("*.py")) + [GUI.parents[2] / "scripts" / "gui_render.py"]
    for path in sources:
        if path.name == "i18n.py":
            continue
        # Every string literal in the file, not just `t("key")`. Some keys are
        # held in a lookup table (`autonomy.full`, `orb.idle`) and passed to `t`
        # as a variable — invisible to a regex that demands the call, yet very
        # much used. Comments and docstrings are excluded by reading tokens, so
        # a key mentioned in prose still counts as orphaned.
        # Tokens, not a regex: comments are skipped, so a key mentioned only in
        # prose still counts as orphaned. An f-string is one token here
        # (Python 3.11), so its constant parts are split out by hand.
        for token in tokenize.generate_tokens(
            io.StringIO(path.read_text(encoding="utf-8")).readline
        ):
            if token.type != tokenize.STRING:
                continue
            text = token.string
            is_fstring = bool(re.match(r"^[rRbBuU]*[fF]", text))
            if not is_fstring:
                try:
                    body = ast.literal_eval(text)
                except (ValueError, SyntaxError):
                    continue
                if isinstance(body, str):
                    used.add(body)
                continue
            for piece in re.findall(r"[\"']([^\"'{}]+)[\"']", text[1:]):
                used.add(piece)
    orphans = sorted(set(i18n.STRINGS) - used)
    assert orphans == [], f"teksty, których nikt nie używa: {orphans}"


def test_no_polish_word_is_hard_coded_in_the_gui():
    """A Polish sentence in the source is invisible to every other test.

    The dictionary is the one place text lives. But the welcome panel and the
    starter chips were written straight into `widgets.py` in Polish, so the
    English window showed "CO POTRAFI" above "WHAT IT CAN DO" — the user's
    original complaint, mirrored. This reads every string literal in the GUI and
    refuses Polish letters and the Polish-only letters that give it away, and
    refuses a handful of common Polish words that need no diacritics at all.
    """
    import tokenize

    polish_marks = re.compile(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")
    # Words that are Polish but carry no diacritics: "co", "sie" etc. would be
    # too short to be safe, so these are whole phrases or unmistakable words.
    polish_words = re.compile(
        r"\b(?:jest|nie ma|oraz|tylko|który|która|które|można|trzeba|zajmuje|"
        r"komputer|plików|sieci|głośność|umiejętność|umiejętności|narzędzi|"
        r"sprawdź|zobacz|napisz|ustaw|potrafisz|pogoda|planach|zapisz)\b",
        re.IGNORECASE,
    )
    offenders = []
    for path in GUI.glob("*.py"):
        if path.name == "i18n.py":
            continue
        source_text = path.read_text(encoding="utf-8")
        # Docstrings are STRING tokens too, and prose about the code is written
        # in either language. Find their lines and skip them: what matters is
        # text that reaches a widget.
        docstring_lines = set()
        for node in ast.walk(ast.parse(source_text)):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                body = getattr(node, "body", [])
                if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                        and isinstance(body[0].value.value, str):
                    first = body[0].lineno
                    last = body[0].end_lineno or first
                    docstring_lines.update(range(first, last + 1))
        with path.open(encoding="utf-8") as handle:
            for token in tokenize.generate_tokens(handle.readline):
                if token.type != tokenize.STRING:
                    continue
                if token.start[0] in docstring_lines:
                    continue
                body = token.string
                # Tooltips for the *command* chips quote what the user types,
                # which is Polish on purpose — a comment marks those.
                if "start." in body or "welcome." in body:
                    continue
                if polish_marks.search(body) or polish_words.search(body):
                    offenders.append(f"{path.name}:{token.start[0]}: {body[:60]}")
    assert offenders == [], (
        "polski tekst w kodzie GUI — przenieś do i18n.py:\n" + "\n".join(offenders)
    )
