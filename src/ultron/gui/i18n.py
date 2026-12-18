"""One place for every word the desktop window says, in both languages.

The window used to be a mix: ``ULTRON``, ``SKILLS``, ``FORGED SKILLS``,
``rescan skills`` and ``Nothing installed`` in English, next to
``BRAK MODELU``, ``WYKUJ UMIEJĘTNOŚĆ`` and ``Napisz, co ma zrobić`` in Polish —
sometimes in the same panel. That is not a language setting, it is a bug, and it
looks like one to anybody who opens the window. A program that cannot decide what
language it speaks reads as a program nobody finished.

The site already solved this with ``data-en`` / ``data-pl`` attributes and a
stored preference. This is the desktop version of the same idea:

* every string lives here, never inline in a widget
* :func:`t` returns the one for the current language
* the language comes from ``ULTRON_LANG``, else from the system locale, else
  Polish — and it is remembered, so a choice survives a restart
* a test walks the GUI source and fails if a literal string sneaks back in

Two languages, because two is what the product actually has. A half-translated
third would be the same bug wearing a hat.
"""

from __future__ import annotations

import json
import locale
import os
from pathlib import Path
from typing import Any, Dict, Optional

LANGS = ("pl", "en")
DEFAULT_LANG = "pl"

#: A language choice belongs with the rest of the user's settings, not next to
#: the source, so it survives an update that replaces the install folder.
def _settings_file() -> Path:
    try:
        from .paths import ultron_home

        return ultron_home() / "ui.json"
    except Exception:  # pragma: no cover - paths should always work
        return Path.home() / ".ultron" / "ui.json"


_CACHE: Optional[str] = None


def detect_language() -> str:
    """``ULTRON_LANG`` → system locale → Polish.

    The environment wins so a test or a launcher can pin it. The system locale
    comes next because somebody running a Polish desktop should not have to
    find a setting to get Polish. Polish is the fallback because this program
    was written in it.
    """
    forced = (os.environ.get("ULTRON_LANG") or "").strip().lower()
    if forced in LANGS:
        return forced
    if forced.startswith("en"):
        return "en"
    if forced.startswith("pl"):
        return "pl"
    try:
        code = (locale.getlocale()[0] or locale.getdefaultlocale()[0] or "").lower()
    except Exception:
        code = ""
    if code.startswith("pl"):
        return "pl"
    if code.startswith("en"):
        return "en"
    return DEFAULT_LANG


def current_language() -> str:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    stored = load_preference()
    _CACHE = stored if stored in LANGS else detect_language()
    return _CACHE


def set_language(lang: str) -> str:
    """Remember a choice. Only a real language is accepted."""
    global _CACHE
    if lang not in LANGS:
        raise ValueError(f"nie ma języka {lang!r}; są: {', '.join(LANGS)}")
    _CACHE = lang
    save_preference(lang)
    return lang


def load_preference() -> Optional[str]:
    path = _settings_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    value = data.get("lang") if isinstance(data, dict) else None
    return value if value in LANGS else None


def save_preference(lang: str) -> None:
    path = _settings_file()
    data: Dict[str, Any] = {}
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(existing, dict):
            data = existing
    except Exception:
        pass
    data["lang"] = lang
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def t(key: str, **fmt: Any) -> str:
    """The string for ``key`` in the current language.

    A missing key raises instead of falling back to the key itself: a window
    showing ``forge.title`` is worse than a window that fails its own test.
    """
    if key not in STRINGS:
        raise KeyError(f"brak tekstu {key!r} — dopisz go do STRINGS")
    entry = STRINGS[key]
    value = entry.get(current_language()) or entry[DEFAULT_LANG]
    return value.format(**fmt) if fmt else value


# ── the strings ───────────────────────────────────────────────────────
# Keys are dotted by area. Both languages are always present; a one-sided entry
# would be the old bug with extra steps, and a test enforces that too.
STRINGS: Dict[str, Dict[str, str]] = {
    # brand / header
    "app.autonomy": {"pl": "AUTONOMIA: {level}", "en": "AUTONOMY: {level}"},
    # The three levels are settings values, not words: shown raw they read as
    # English in a Polish window ("AUTONOMIA: FULL").
    "autonomy.full": {"pl": "PEŁNA", "en": "FULL"},
    "autonomy.tiered": {"pl": "STOPNIOWA", "en": "TIERED"},
    "autonomy.confirm": {"pl": "Z POTWIERDZENIEM", "en": "WITH CONFIRMATION"},
    "app.update_available": {"pl": "JEST AKTUALIZACJA", "en": "UPDATE AVAILABLE"},
    "app.updating": {"pl": "AKTUALIZUJĘ…", "en": "UPDATING…"},
    "app.update_failed": {"pl": "AKTUALIZACJA NIE UDAŁA SIĘ", "en": "UPDATE FAILED"},
    "app.update_prompt": {
        "pl": "Pobrać i zainstalować {version}?\n\nAktualizacja jest sprawdzana "
              "skrótem SHA-256, zanim cokolwiek zostanie podmienione. Ultron "
              "zrestartuje się, gdy skończy.",
        "en": "Download and install {version}?\n\nThe update is verified with "
              "SHA-256 before anything is replaced. Ultron will restart itself "
              "when it is done.",
    },
    "app.update_button": {"pl": "ZAKTUALIZUJ", "en": "UPDATE"},
    "app.start_failed": {"pl": "Nie udało się uruchomić:", "en": "Failed to start:"},
    # The images panel: the draw command's folder, on screen.
    "tab.images": {"pl": "OBRAZY", "en": "IMAGES"},
    "img.prompt.placeholder": {
        "pl": "Opisz obraz — np. kot astronom na dachu obserwatorium",
        "en": "Describe the picture — e.g. an astronomer cat on an observatory roof",
    },
    "img.make": {"pl": "Narysuj", "en": "Draw"},
    "img.refresh": {"pl": "Odśwież", "en": "Refresh"},
    "img.open.folder": {"pl": "Otwórz folder", "en": "Open folder"},
    "img.delete": {"pl": "Usuń zaznaczone", "en": "Delete selected"},
    "img.empty": {
        "pl": "Tu pojawią się obrazy z polecenia draw i z tego panelu.",
        "en": "Images from the draw command and from this panel will appear here.",
    },
    "img.busy": {"pl": "Rysuję…", "en": "Drawing…"},
    "img.saved": {"pl": "Zapisane: {path} — {meta}", "en": "Saved: {path} — {meta}"},
    "img.error": {"pl": "Nie udało się: {reason}", "en": "Failed: {reason}"},
    "img.deleted": {"pl": "Usunięto: {name}", "en": "Deleted: {name}"},
    "img.item.tip": {"pl": "{name} — {when}", "en": "{name} — {when}"},
    "img.reason.empty-prompt": {"pl": "pusty opis obrazu", "en": "empty picture description"},
    "img.reason.not-selected": {"pl": "nic nie zaznaczone", "en": "nothing selected"},
    "img.reason.refused": {
        "pl": "ten plik nie należy do folderu obrazów",
        "en": "that file is not in the images folder",
    },
    # Startup breadcrumbs for the log: "klikam i nic nie ma" was reported from
    # a real machine, and a window that narrates its own startup is the only
    # way to say which step swallowed it.
    "app.log.start": {"pl": "gui: start", "en": "gui: start"},
    "app.log.settings": {"pl": "gui: ustawienia wczytane", "en": "gui: settings loaded"},
    "app.log.qt": {"pl": "gui: QApplication gotowy", "en": "gui: QApplication ready"},
    "app.log.permissions_open": {"pl": "gui: okno zgód", "en": "gui: permissions dialog"},
    "app.log.permissions_done": {"pl": "gui: zgody zamknięte", "en": "gui: permissions closed"},
    "app.log.window_built": {"pl": "gui: okno główne zbudowane", "en": "gui: main window built"},
    "app.log.window_shown": {"pl": "gui: okno pokazane — pętla zdarzeń", "en": "gui: window shown — event loop"},
    "app.log.window_failed": {"pl": "gui: okno główne nie powstało", "en": "gui: main window failed to build"},

    # sidebar
    # The tile counts what was forged, not everything installed. It used to be
    # labelled "UMIEJĘTNOŚCI: 0" while the list right under it showed sixteen
    # built-ins — a header that contradicted its own sidebar.
    "side.forged": {"pl": "WŁASNE", "en": "FORGED"},
    "side.skills_tip": {
        "pl": "{total} umiejętności w sumie, {forged} własnych",
        "en": "{total} skills installed, {forged} forged",
    },
    "side.memories": {"pl": "WSPOMNIENIA", "en": "MEMORIES"},
    "side.tools": {"pl": "NARZĘDZIA", "en": "TOOLS"},
    "side.capabilities": {"pl": "CO POTRAFI", "en": "WHAT IT CAN DO"},
    "side.refresh": {"pl": "odśwież listę", "en": "refresh the list"},
    # The filter and the badges all read manifest fields. A badge the manifest
    # cannot back is a badge that lies, so there are only these three.
    # The settings screen. Brahma has one; this window configured itself
    # through .env and a CLI command, which is a different product.
    "settings.title": {"pl": "Ustawienia", "en": "Settings"},
    "settings.open": {"pl": "ustawienia", "en": "settings"},
    "settings.intro": {
        "pl": "Model, klucz i poziom autonomii. Zapis trafia do pliku .env, "
              "więc obowiązuje także po restarcie.",
        "en": "Model, key and autonomy level. Saving writes to .env, so it "
              "applies after a restart too.",
    },
    "settings.autonomy": {"pl": "AUTONOMIA", "en": "AUTONOMY"},
    "settings.autonomy_hint": {
        "pl": "PEŁNA działa sama; STOPNIOWA pyta o rzeczy ryzykowne; "
              "Z POTWIERDZENIEM pyta o każdą zmianę w kodzie.",
        "en": "FULL acts alone; TIERED asks about risky things; "
              "WITH CONFIRMATION asks about every change to code.",
    },
    "settings.models": {"pl": "MODELE", "en": "MODELS"},
    "settings.local": {"pl": "MODEL LOKALNY", "en": "LOCAL MODEL"},
    "settings.key_placeholder": {"pl": "klucz API — zostaw puste, by nie zmieniać", "en": "API key — leave empty to keep the current one"},
    "settings.model_placeholder": {"pl": "nazwa modelu", "en": "model name"},
    "settings.ollama_address": {"pl": "adres lokalny, np. http://127.0.0.1:11434/v1", "en": "local address, e.g. http://127.0.0.1:11434/v1"},
    "settings.test": {"pl": "sprawdź", "en": "test"},
    "settings.testing": {"pl": "pytam…", "en": "asking…"},
    "settings.test_ok": {"pl": "odpowiedział", "en": "answered"},
    "settings.test_failed": {"pl": "nie odpowiedział", "en": "no answer"},
    "settings.no_test": {"pl": "brak testu", "en": "no test"},
    "settings.save": {"pl": "Zapisz", "en": "Save"},
    "settings.cancel": {"pl": "Anuluj", "en": "Cancel"},
    "settings.saved": {"pl": "zapisano w {path}", "en": "saved to {path}"},
    "settings.save_failed": {"pl": "nie udało się zapisać: {error}", "en": "could not save: {error}"},
    "side.filter": {"pl": "szukaj umiejętności…", "en": "search skills…"},
    "side.count": {"pl": "{shown} z {total}", "en": "{shown} of {total}"},
    "side.no_match": {"pl": "nic nie pasuje do filtra", "en": "nothing matches the filter"},
    "side.badge.network": {"pl": "sieć", "en": "network"},
    "side.badge.process": {"pl": "procesy", "en": "runs programs"},
    "side.badge.offline": {"pl": "offline", "en": "offline"},
    "side.badge.tip": {"pl": "{name} — {tip}", "en": "{name} — {tip}"},
    # "used 12x, 3 days ago" — read from the events table, and saying "never"
    # rather than hiding the line when the answer is zero. A blank is not a
    # fact; "never used" is.
    "side.usage": {"pl": "użyta {count}×", "en": "used {count}×"},
    "side.usage.never": {"pl": "jeszcze nie użyta", "en": "never used"},
    "side.usage.tip": {"pl": "ostatnio: {ago}", "en": "last: {ago}"},
    "side.ago.now": {"pl": "przed chwilą", "en": "just now"},
    "side.ago.minutes": {"pl": "{n} min temu", "en": "{n} min ago"},
    "side.ago.hours": {"pl": "{n} godz. temu", "en": "{n} h ago"},
    "side.ago.days": {"pl": "{n} dni temu", "en": "{n} days ago"},
    "side.legend": {
        "pl": "N sieć · P procesy · O offline",
        "en": "N network · P runs programs · O offline",
    },
    "side.badge.network_tip": {
        "pl": "ta umiejętność może wyjść do sieci",
        "en": "this skill may reach the network",
    },
    "side.badge.process_tip": {
        "pl": "ta umiejętność uruchamia programy na komputerze",
        "en": "this skill runs programs on this machine",
    },
    "side.badge.offline_tip": {
        "pl": "ta umiejętność pracuje bez sieci",
        "en": "this skill works without a network",
    },
    "console.use_skill": {"pl": "użyj umiejętności {name}", "en": "use the skill {name}"},
    "console.want_to": {"pl": "Chcę to zrobić: {command}", "en": "I want to do this: {command}"},
    "app.language_tooltip": {"pl": "Język / Language", "en": "Language / Język"},
    "side.forged_version": {"pl": "v{version} · wykuła", "en": "v{version} · forged"},
    "side.nothing_installed": {
        "pl": "Nic nie zainstalowano — spróbuj `ultron doctor`",
        "en": "Nothing installed — try `ultron doctor`",
    },

    # footer
    "foot.providers": {"pl": "dostawcy: {names}", "en": "providers: {names}"},
    "foot.providers_none": {"pl": "brak skonfigurowanego dostawcy", "en": "no provider configured"},
    "foot.home": {"pl": "katalog: {path}", "en": "home: {path}"},
    "foot.autonomy": {"pl": "autonomia: {level}", "en": "autonomy: {level}"},

    # tabs
    "tab.console": {"pl": "KONSOLA", "en": "CONSOLE"},
    "tab.forge": {"pl": "KUŹNIA", "en": "FORGE"},
    "tab.heal": {"pl": "SAMOLECZENIE", "en": "SELF-HEAL"},
    "tab.reverse": {"pl": "ŚLEDZTWO", "en": "REVERSE"},

    # console
    "console.placeholder": {
        "pl": "Napisz, co ma zrobić — np. „sprawdź komputer”, „co zajmuje dysk”, "
              "„uczę się czytać CSV”",
        "en": "Say what it should do — e.g. \"check this computer\", \"what is taking "
              "up disk\", \"I am learning to read CSV\"",
    },
    "console.send": {"pl": "WYŚLIJ", "en": "SEND"},

    # welcome panel
    "welcome.heading": {
        "pl": "Napisz, co ma zrobić. Albo wybierz jeden z startów.",
        "en": "Say what it should do. Or pick one of the starts.",
    },
    # The welcome panel and the starter chips were written in Polish, in
    # strings, in the code. In English mode the whole panel stayed Polish —
    # the same bug the user reported, mirrored. Every word of it is a key now.
    # These lived as Polish strings in app.py, where no test could see them:
    # the consent screen, three forge/heal placeholders and the reverser.
    "consent.group.device": {"pl": "Urządzenie", "en": "Device"},
    "consent.group.files": {"pl": "Pliki", "en": "Files"},
    "consent.group.network": {"pl": "Sieć", "en": "Network"},
    "consent.group.apps": {"pl": "Aplikacje i okna", "en": "Apps and windows"},
    "consent.group.vision": {"pl": "Wzrok", "en": "Vision"},
    "consent.group.automation": {"pl": "Automatyzacja", "en": "Automation"},
    "consent.permission": {"pl": "{title}   ·   {risk}", "en": "{title}   ·   {risk}"},
    "risk.low": {"pl": "niskie ryzyko", "en": "low risk"},
    "risk.medium": {"pl": "średnie ryzyko", "en": "medium risk"},
    "risk.high": {"pl": "wysokie ryzyko", "en": "high risk"},
    "consent.remembered": {
        "pl": "Zaznacz, na co Ultron może mieć dostęp. Ten wybór jest "
              "zapamiętany i obowiązuje zawsze; nie zapyta ponownie przy każdej "
              "czynności.",
        "en": "Tick what Ultron may reach. This choice is remembered and always "
              "applies; it will not ask again for every action.",
    },
    "forge.goal.placeholder": {
        "pl": "czego ma się nauczyć, np. „zamień plik CSV na JSON i podsumuj kolumny”",
        "en": "what it should learn, e.g. \"turn a CSV into JSON and summarise the columns\"",
    },
    "forge.context.placeholder": {
        "pl": "opcjonalnie: ograniczenia, np. „bez wysyłania danych do sieci”",
        "en": "optional: constraints, e.g. \"without sending data to the network\"",
    },
    "read.target.placeholder": {
        "pl": "cel: lokalna ścieżka do twojej aplikacji albo adres URL",
        "en": "target: a local path to your app, or a URL",
    },
    # ── MCP ────────────────────────────────────────────────────────────
    "settings.mcp": {"pl": "SERWERY MCP", "en": "MCP SERVERS"},
    "settings.mcp_hint": {
        "pl": "Dodaj serwer w terminalu: ultron mcp add. Tutaj go włączysz lub wyłączysz.",
        "en": "Add a server in the terminal: ultron mcp add. Turn it on or off here.",
    },
    "settings.mcp_none": {
        "pl": "Nie skonfigurowano żadnego serwera MCP.",
        "en": "No MCP server is configured.",
    },
    "settings.mcp_running_on": {"pl": "działa · {command}", "en": "running · {command}"},
    "settings.mcp_stopped_on": {"pl": "zatrzymany · {command}", "en": "stopped · {command}"},
    "settings.mcp_error": {
        "pl": "Nie mogę wczytać konfiguracji MCP: {reason}",
        "en": "Cannot read the MCP configuration: {reason}",
    },

    # ── update ─────────────────────────────────────────────────────────
    "settings.update": {"pl": "AKTUALIZACJA", "en": "UPDATE"},
    "settings.update_current": {
        "pl": "Ta kopia to wersja {version}, tryb aktualizacji: {mode}.",
        "en": "This copy is version {version}, update mode: {mode}.",
    },
    "settings.update_check": {"pl": "sprawdź teraz", "en": "check now"},
    "settings.update_checking": {"pl": "sprawdzam…", "en": "checking…"},
    "settings.update_source": {"pl": "Źródło aktualizacji", "en": "Update source"},
    "settings.auto_updates": {"pl": "Sprawdzaj aktualizacje automatycznie", "en": "Check for updates automatically"},
    "settings.appearance": {"pl": "WYGLĄD", "en": "APPEARANCE"},
    "settings.theme": {"pl": "Motyw", "en": "Theme"},
    "settings.theme.system": {"pl": "Systemowy", "en": "System"},
    "settings.theme.light": {"pl": "Jasny", "en": "Light"},
    "settings.theme.dark": {"pl": "Ciemny", "en": "Dark"},
    "settings.tray": {"pl": "ZASOBNIK", "en": "TRAY"},
    "settings.tray_enabled": {"pl": "Ikona w zasobniku systemowym", "en": "Show the tray icon"},
    "settings.close_to_tray": {"pl": "Zamykaj okno do zasobnika", "en": "Close the window into the tray"},
    "settings.logs": {"pl": "LOGI", "en": "LOGS"},
    "settings.open_log_folder": {"pl": "Otwórz folder logu", "en": "Open the log folder"},
    "tray.show": {"pl": "Pokaż", "en": "Show"},
    "tray.hide": {"pl": "Ukryj", "en": "Hide"},
    "tray.new_chat": {"pl": "Nowe zapytanie", "en": "New chat"},
    "tray.refresh": {"pl": "Odśwież", "en": "Refresh"},
    "tray.updates": {"pl": "Sprawdź aktualizacje", "en": "Check for updates"},
    "tray.quit": {"pl": "Wyjdź", "en": "Quit"},
    "settings.update_available": {"pl": "Jest nowsza wersja: {version}.", "en": "There is a newer version: {version}."},
    "settings.update_none": {"pl": "To najnowsza wersja.", "en": "This is the latest one."},
    "settings.update_error": {"pl": "Nie udało się sprawdzić: {reason}", "en": "Could not check: {reason}"},
    "settings.update_mode.binary": {
        "pl": "Zainstalowana kopia podmienia się sama: pobiera wydanie, sprawdza sumę SHA256 i restartuje.",
        "en": "An installed copy replaces itself: it downloads the release, checks the SHA256 and restarts.",
    },
    "settings.update_mode.git": {
        "pl": "To kopia ze źródeł — aktualizujesz ją przez `git pull`, nie przez podmianę pliku.",
        "en": "This runs from a source checkout — update it with `git pull`, not by swapping files.",
    },
    "settings.update_mode.pip": {
        "pl": "To pakiet zainstalowany pipem — aktualizujesz go przez `pip install -U ultron`.",
        "en": "This is a pip-installed package — update it with `pip install -U ultron`.",
    },
    "settings.update_mode.none": {
        "pl": "Nie wiem, jak ta kopia jest zainstalowana, więc nie proponuję podmiany.",
        "en": "This copy's install method is unknown, so no in-place update is offered.",
    },

    # ── plugins ────────────────────────────────────────────────────────
    "tab.plugins": {"pl": "WTYCZKI", "en": "PLUGINS"},
    "plugins.row": {
        "pl": "{mark} {name}  wersja {version}  ·  {kind}",
        "en": "{mark} {name}  v{version}  ·  {kind}",
    },
    "plugins.filter.placeholder": {
        "pl": "szukaj po nazwie albo opisie…",
        "en": "search by name or description…",
    },
    "plugins.refresh": {"pl": "odśwież", "en": "refresh"},
    "plugins.toggle": {"pl": "włącz / wyłącz", "en": "enable / disable"},
    "plugins.remove": {"pl": "usuń", "en": "remove"},
    "plugins.kind.builtin": {"pl": "wbudowana", "en": "shipped with it"},
    "plugins.kind.user": {"pl": "twoja własna", "en": "written by you"},
    "plugins.status.empty": {
        "pl": "Wyłączona wtyczka nie jest w ogóle ładowana — model nie widzi jej nazwy.",
        "en": "A disabled plugin is not loaded at all — the model never sees its name.",
    },
    "plugins.status.count": {
        "pl": "{enabled} z {total} włączonych. Wyłączona wtyczka nie jest ładowana — znika z listy narzędzi modelu.",
        "en": "{enabled} of {total} on. A disabled plugin is not loaded — it leaves the model's tool list.",
    },
    "plugins.failed": {"pl": "Nie wyszło: {reason}", "en": "That did not work: {reason}"},
    "plugins.changed": {
        "pl": "Wtyczki: {name} — {state}",
        "en": "Plugins: {name} — {state}",
    },
    "plugins.state.on": {"pl": "włączona", "en": "on"},
    "plugins.state.off": {"pl": "wyłączona", "en": "off"},
    "plugins.removed": {"pl": "Usunięto wtyczkę {name}", "en": "Removed the plugin {name}"},

    # ── camera ─────────────────────────────────────────────────────────
    "tab.camera": {"pl": "KAMERA", "en": "CAMERA"},
    "camera.grab": {"pl": "zrób zdjęcie", "en": "take a photo"},
    "camera.ask": {"pl": "zapytaj", "en": "ask"},
    "camera.question.placeholder": {
        "pl": "np. co jest przede mną? co mówi ta etykieta?",
        "en": "e.g. what is in front of me? what does this label say?",
    },
    "camera.preview.empty": {"pl": "brak zdjęcia", "en": "no photo yet"},
    "camera.status": {
        "pl": "Zdjęcie trafia do modelu i nigdzie indziej — na dysk tylko na wyraźne życzenie.",
        "en": "The photo goes to the model and nowhere else — to disk only on request.",
    },
    "camera.grabbing": {"pl": "Robię zdjęcie…", "en": "Taking a photo…"},
    "camera.thinking": {"pl": "Patrzę…", "en": "Looking…"},
    "camera.captured": {
        "pl": "Zdjęcie: {width}×{height}, {kb} KB, przez {backend}",
        "en": "Photo: {width}×{height}, {kb} KB, via {backend}",
    },
    "camera.unavailable": {"pl": "Kamera niedostępna: {reason}", "en": "Camera unavailable: {reason}"},
    "camera.failed": {"pl": "Nie wyszło: {reason}", "en": "That did not work: {reason}"},
    # Only the screenshot script reads these two: it needs a question and an
    # answer to photograph, and a hard-coded Polish answer showed up in the
    # English frame. Text a person can see belongs in here, not in a script.
    "camera.screenshot.question": {
        "pl": "co jest na tym zdjęciu?",
        "en": "what is in this photo?",
    },
    "camera.screenshot.answer": {
        "pl": 'Biała kartka z odręcznym napisem "backlog: 3" i strzałką w prawo.',
        "en": 'A white card with "backlog: 3" written on it and an arrow to the right.',
    },

    # ── permissions ────────────────────────────────────────────────────
    "settings.permissions": {"pl": "UPRAWNIENIA", "en": "PERMISSIONS"},
    "settings.permissions_hint": {
        "pl": "Czego Ultron może dotknąć. Bez zgody odmawia i mówi, dlaczego.",
        "en": "What Ultron may touch. Without consent it refuses and says why.",
    },
    "settings.permissions_error": {
        "pl": "Nie mogę wczytać uprawnień: {reason}",
        "en": "Cannot read the permissions: {reason}",
    },

    # ── spectrum ───────────────────────────────────────────────────────
    "spectrum.idle": {
        "pl": "Wskaźnik mikrofonu — rusza się tylko wtedy, gdy coś słychać",
        "en": "Microphone meter — moves only while something is being heard",
    },

    # ── documents ──────────────────────────────────────────────────────
    "tab.docs": {"pl": "DOKUMENTY", "en": "DOCUMENTS"},
    "doc.kind.docx": {"pl": "Word (.docx)", "en": "Word (.docx)"},
    "doc.kind.xlsx": {"pl": "Arkusz (.xlsx)", "en": "Spreadsheet (.xlsx)"},
    "doc.kind.pptx": {"pl": "Prezentacja (.pptx)", "en": "Slides (.pptx)"},
    "doc.kind.pdf": {"pl": "PDF", "en": "PDF"},
    "doc.title.placeholder": {"pl": "tytuł dokumentu", "en": "document title"},
    "doc.body.placeholder": {
        "pl": "Treść. Pusta linia = nowy akapit (w PowerPoint nowy slajd).",
        "en": "Body. A blank line starts a new paragraph (a new slide in PowerPoint).",
    },
    "doc.hint.docx": {
        "pl": "Akapit na blok, pierwsza linia jako nagłówek.",
        "en": "One paragraph per block, the first line as a heading.",
    },
    "doc.hint.xlsx": {
        "pl": "Wiersze z pola poniżej, kolumny rozdzielone tabulatorem lub przecinkiem.",
        "en": "One row per line, columns separated by a tab or a comma.",
    },
    "doc.hint.pptx": {
        "pl": "Slajd na blok: pierwsza linia to tytuł, resztę stanowi treść.",
        "en": "One slide per block: the first line is the title, the rest is the body.",
    },
    "doc.hint.pdf": {
        "pl": "Ten sam podział na bloki co Word; czcionka dobierana pod polskie znaki.",
        "en": "The same blocks as Word; the font is chosen for Polish characters.",
    },
    "doc.make": {"pl": "utwórz plik", "en": "make the file"},
    "doc.open": {"pl": "pokaż folder", "en": "show the folder"},
    "doc.untitled": {"pl": "Bez tytułu", "en": "Untitled"},
    "doc.saved": {"pl": "Zapisane: {path} — {summary}", "en": "Saved: {path} — {summary}"},
    "doc.error.empty": {
        "pl": "Puste pole treści — nie ma czego zapisać.",
        "en": "The body is empty — there is nothing to save.",
    },
    "doc.error.failed": {"pl": "Nie udało się: {reason}", "en": "Could not write it: {reason}"},

    # ── voice ──────────────────────────────────────────────────────────
    # The label says what the button does right now, not what it could do
    # later: "mikrofon" vs "nagrywam…" is the difference between a control and
    # a mystery, and a recording nobody notices is a recording nobody wanted.
    "voice.mic.idle": {"pl": "🎙 mikrofon", "en": "🎙 mic"},
    "voice.mic.recording": {"pl": "● nagrywam…", "en": "● recording…"},
    "voice.mic.thinking": {"pl": "◌ rozpoznaję…", "en": "◌ transcribing…"},
    "voice.mic.talking": {"pl": "◉ mówię…", "en": "◉ speaking…"},
    "voice.mic.tip": {
        "pl": "Mów — nagranie skończy się, gdy przestaniesz. Tekst wpadnie do pola.",
        "en": "Speak — the clip ends when you stop. The text lands in the input.",
    },
    "voice.speak.off": {"pl": "czytaj: nie", "en": "read aloud: off"},
    "voice.speak.on": {"pl": "czytaj: tak", "en": "read aloud: on"},
    "voice.speak.tip": {
        "pl": "Czy odpowiedzi mają być czytane na głos",
        "en": "Whether answers are spoken out loud",
    },
    "voice.speak.unavailable": {
        "pl": "Brak silnika mowy — doinstaluj: pip install 'ultron[voice]'",
        "en": "No speech engine — install: pip install 'ultron[voice]'",
    },
    "voice.speak.failed": {
        "pl": "Czytanie nie działa: {reason}",
        "en": "Reading aloud failed: {reason}",
    },
    "voice.speak.failed_line": {
        "pl": "Nie udało się przeczytać odpowiedzi ({reason}). Wyłączyłem czytanie — "
              "komenda `ultron doctor` sprawdzi, czego brakuje.",
        "en": "Could not read the answer aloud ({reason}). I turned read-aloud off — "
              "`ultron doctor` will say what is missing.",
    },
    "voice.error.no_mic": {
        "pl": "Nie mogę nagrać: {reason}",
        "en": "Cannot record: {reason}",
    },
    "voice.error.no_stt": {
        "pl": "Usłyszałem, ale nie mam czym rozpoznać mowy: {reason}",
        "en": "Heard you, but have nothing to transcribe with: {reason}",
    },
    "voice.heard": {"pl": "Usłyszałem: {text}", "en": "Heard: {text}"},

    # Short on purpose: the input row holds five controls and the full word
    # "szczegóły" was clipped to "zęc…" — a button nobody can read is a button
    # nobody presses.
    "console.details": {"pl": "wynik", "en": "output"},
    "console.hide_details": {"pl": "zwiń", "en": "less"},
    "console.details.tip": {
        "pl": "Pokaż pełny wynik każdego kroku, nie tylko pierwsze 90 znaków",
        "en": "Show every step's full result, not just the first 90 characters",
    },

    "welcome.col.can": {"pl": "CO POTRAFI", "en": "WHAT IT CAN DO"},
    # The counts are placeholders, not words. "16 umiejętności / 25 narzędzi"
    # was typed into the code; the program ships 35 and 74 today, and the
    # welcome screen was advertising the number of the week it was written.
    "welcome.col.can.1": {"pl": "{n} umiejętności", "en": "{n} skills"},
    "welcome.col.can.1.d": {
        "pl": "pliki, sieć, ekran, schowek, system",
        "en": "files, network, screen, clipboard, system",
    },
    "welcome.col.can.2": {"pl": "{n} narzędzi", "en": "{n} tools"},
    "welcome.col.can.2.d": {
        "pl": "dla modelu, z prawami i audytem",
        "en": "for the model, with permissions and an audit trail",
    },
    "welcome.col.can.3": {"pl": "Kucie i leczenie", "en": "Forging and healing"},
    "welcome.col.can.3.d": {
        "pl": "pisze nowe umiejętności, naprawia własne błędy",
        "en": "writes new skills, repairs its own mistakes",
    },
    "welcome.col.start": {"pl": "OD CZEGO ZACZĄĆ", "en": "WHERE TO START"},
    "welcome.col.start.1": {"pl": "Sprawdź maszynę", "en": "Inspect the machine"},
    "welcome.col.start.1.d": {"pl": "„sprawdź komputer”", "en": '"check this computer"'},
    "welcome.col.start.2": {
        "pl": "Zobacz, co zajmuje dysk",
        "en": "See what is using the disk",
    },
    "welcome.col.start.2.d": {"pl": "„co zajmuje dysk”", "en": '"what is taking up disk"'},
    "welcome.col.start.3": {
        "pl": "Napisz nową umiejętność",
        "en": "Write a new skill",
    },
    "welcome.col.start.3.d": {"pl": "„uczę się czytać CSV”", "en": '"I am learning to read CSV"'},
    "welcome.col.wont": {"pl": "CZEGO NIE ZROBI", "en": "WHAT IT WON'T DO"},
    "welcome.col.wont.1": {"pl": "Nie usunie plików", "en": "Won't delete files"},
    "welcome.col.wont.1.d": {"pl": "bez pytania i bez cofnięcia", "en": "without asking, without undo"},
    "welcome.col.wont.2": {"pl": "Nie wyjdzie do sieci", "en": "Won't reach the network"},
    "welcome.col.wont.2.d": {"pl": "bez twojej zgody", "en": "without your consent"},
    "welcome.col.wont.3": {"pl": "Nie zadziała po cichu", "en": "Won't work quietly"},
    "welcome.col.wont.3.d": {
        "pl": "każdy krok trafia do dziennika",
        "en": "every step goes into the log",
    },
    "welcome.ready.ok": {"pl": "działa", "en": "running"},
    "welcome.ready.none": {"pl": "brak", "en": "none"},
    "welcome.ready.net": {"pl": "sieć", "en": "network"},
    "welcome.ready.net.on": {"pl": "dozwolona", "en": "allowed"},
    "welcome.ready.net.off": {"pl": "zablokowana", "en": "blocked"},
    "welcome.ready.window": {"pl": "okno", "en": "window"},
    "welcome.ready.model": {"pl": "model", "en": "model"},
    "start.weather": {"pl": "Jaka pogoda?", "en": "What's the weather?"},
    "start.weather.cmd": {"pl": "jaka pogoda", "en": "what is the weather"},
    "start.plan": {"pl": "Co mam w planach?", "en": "What's on my schedule?"},
    "start.plan.cmd": {"pl": "co mam w kalendarzu", "en": "what is in my calendar"},
    "start.net": {"pl": "Sprawdź w sieci", "en": "Look it up online"},
    "start.net.cmd": {"pl": "kto to był Kopernik", "en": "who was Copernicus"},
    "start.machine": {"pl": "Sprawdź maszynę", "en": "Inspect the machine"},
    "start.machine.cmd": {"pl": "sprawdź komputer", "en": "check this computer"},
    "start.disk": {"pl": "Co zajmuje dysk", "en": "What is using the disk"},
    "start.disk.cmd": {"pl": "co zajmuje dysk", "en": "what is taking up disk"},
    "start.lan": {"pl": "Kto jest w sieci", "en": "Who is on the network"},
    "start.lan.cmd": {"pl": "kto jest w sieci", "en": "who is on the network"},
    "start.save": {"pl": "Zapisz stan pracy", "en": "Save the state of the work"},
    "start.save.cmd": {"pl": "zapisz stan pracy", "en": "save the state of the work"},
    "start.abilities": {"pl": "Co potrafisz", "en": "What can you do"},
    "start.abilities.cmd": {"pl": "co potrafisz", "en": "what can you do"},
    "start.volume": {"pl": "Ustaw głośność", "en": "Set the volume"},
    "start.volume.cmd": {"pl": "ustaw głośność na 30%", "en": "set the volume to 30%"},
    "welcome.sub": {
        "pl": "Każde polecenie przechodzi przez ten sam audyt, plan i weryfikację — "
              "tak samo jak w terminalu.",
        "en": "Every command goes through the same audit, plan and verification — "
              "the same as in the terminal.",
    },
    "welcome.starts": {"pl": "ALBO ZACZNIJ OD TEGO", "en": "OR START WITH ONE OF THESE"},

    # forge
    "forge.title": {
        "pl": "KUŹNIA — opisujesz umiejętność, Ultron pisze ją i sprawdza w sandboxie",
        "en": "FORGE — describe a skill, Ultron writes it and proves it in a sandbox",
    },
    "forge.button": {"pl": "WYKUJ UMIEJĘTNOŚĆ", "en": "FORGE THE SKILL"},
    "forge.empty": {
        "pl": "Tu pojawi się manifest, kod i wynik prób z sandboxa.\n\n"
              "Ultron nie zainstaluje umiejętności, której testy nie przejdą.",
        "en": "The manifest, the code and the sandbox result will appear here.\n\n"
              "Ultron will not install a skill whose tests do not pass.",
    },

    # self-heal
    "heal.title": {
        "pl": "SAMOLECZENIE — wklej traceback, dostaniesz sprawdzoną poprawkę albo wycofanie",
        "en": "SELF-HEAL — paste a traceback, get a proven fix or a rollback",
    },
    "heal.button": {"pl": "ZDIAGNOZUJ I NAPRAW", "en": "DIAGNOSE AND FIX"},
    "heal.propose_only": {"pl": "TYLKO PROPONUJ", "en": "PROPOSE ONLY"},
    "heal.empty": {
        "pl": "Tu pojawi się diagnoza, proponowana zmiana i wynik testów.\n\n"
              "Jeśli testy nie przejdą, zmiana zostanie wycofana automatycznie.",
        "en": "The diagnosis, the proposed change and the test result will appear here."
              "\n\nIf the tests do not pass, the change is rolled back automatically.",
    },

    # reverse (REA)
    "rea.title": {
        "pl": "ŚLEDZTWO — śledztwo oparte na dowodach (REA), tylko na twoich aplikacjach",
        "en": "REVERSE — evidence-based investigation (REA), your own applications only",
    },
    "rea.placeholder": {
        "pl": "pytanie, np. „jak działa wyszukiwarka?”",
        "en": "a question, e.g. \"how does the search work?\"",
    },
    "rea.button": {"pl": "ZAPLANUJ ŚLEDZTWO", "en": "PLAN THE INVESTIGATION"},
    "rea.building": {"pl": "Buduję plan śledztwa…", "en": "Building the investigation plan…"},
    "rea.empty": {
        "pl": "Tu pojawi się plan śledztwa: jakie dowody zbierać, czym i w jakiej kolejności.\n\n"
              "Ultron nie zgaduje — każdy wniosek musi mieć dowód, który możesz sprawdzić.",
        "en": "The investigation plan will appear here: which evidence to collect, "
              "with what, in what order.\n\nUltron does not guess — every conclusion "
              "needs evidence you can check.",
    },

    # the no-model banner
    "nomodel.title": {
        "pl": "BRAK MODELU — Ultron nie ma czym odpowiedzieć",
        "en": "NO MODEL — Ultron has nothing to answer with",
    },
    "nomodel.detail": {
        "pl": ("Potrzebuje jednego klucza dostawcy. Wpisz go do .env w folderze "
               "danych (ścieżka jest na dole okna; wzór: .env.example) albo "
               "zainstaluj model lokalny. Możesz też kliknąć \u201eustawienia\u201d i wpisać "
               "klucz tam. Potem uruchom `ultron doctor` — powie, którego dostawcę znalazł."),
        "en": ("It needs one provider key. Put it in .env in the data folder (the "
               "path is in the status bar; see .env.example), or install a local "
               "model — or click \u201csettings\u201d and type the key there. Then run "
               "`ultron doctor` — it names the provider it found."),
    },

    # first-run consent
    "consent.title": {"pl": "Jedno okno zgód — i koniec pytań", "en": "One consent screen — and no more questions"},
    "consent.intro": {
        "pl": "Wszystko można zmienić później w Ustawieniach → Uprawnienia.",
        "en": "Everything can be changed later in Settings → Permissions.",
    },
    "consent.select_all": {"pl": "Zaznacz wszystko", "en": "Select all"},
    "consent.accept": {"pl": "Zapisz i uruchom", "en": "Save and start"},

    # the state orb and the live counter
    # Short labels for the line beside the orb (the `orb.*` entries above are
    # full tooltip sentences — a tooltip and a caption are not the same text).
    "orb.label.idle": {"pl": "gotów", "en": "ready"},
    "orb.label.listening": {"pl": "słucham", "en": "listening"},
    "orb.label.thinking": {"pl": "myślę", "en": "thinking"},
    "orb.label.acting": {"pl": "wykonuję", "en": "running"},
    "orb.label.muted": {"pl": "wyciszony", "en": "muted"},
    "orb.label.error": {"pl": "błąd", "en": "error"},
    "orb.idle": {"pl": "Bezczynny", "en": "Idle"},
    "orb.listening": {"pl": "Słucham", "en": "Listening"},
    "orb.thinking": {"pl": "Myślę", "en": "Thinking"},
    "orb.acting": {"pl": "Wykonuję", "en": "Running a tool"},
    "orb.muted": {"pl": "Wyciszony", "en": "Muted"},
    "orb.error": {"pl": "Błąd", "en": "Error"},
    "hud.events": {"pl": "{count} zdarzeń", "en": "{count} events"},

    # malfunction / self-repair banner
    "malfunction.title": {"pl": "AWARIA — trwa samonaprawa", "en": "MALFUNCTION — self-repair in progress"},
    "malfunction.fixed": {"pl": "SAMONAPRAWA ZAKOŃCZONA", "en": "SELF-REPAIR COMPLETE"},
}


def missing_translations() -> Dict[str, list]:
    """Keys that are not present in every language. Empty is the only good answer."""
    return {key: [lang for lang in LANGS if not entry.get(lang)]
            for key, entry in STRINGS.items()
            if any(not entry.get(lang) for lang in LANGS)}
