"""Permission grants: asked once, at setup, and then remembered.

The design goal is the one the user stated plainly: *do not ask me about a
permission every time you need it, and do not ask me one at a time*. So there
is exactly one moment where consent is collected — first run — and it presents
every capability the app can ever use, grouped, with a plain-language reason
and a risk label. After that the answer is stored and reused until the user
changes it deliberately.

Three states matter:

* ``unasked``   — no store on disk. Nothing was ever consented to.
* ``granted``   — this permission id was allowed, with a timestamp.
* ``revoked``   — explicitly denied (distinct from "never granted": a revoke is
                  a decision and must not be silently re-asked by onboarding).

A capability that needs an ungranted permission raises :class:`PermissionDenied`
carrying enough context for the agent to explain itself in one sentence and tell
the user where the switch is — rather than failing with a traceback.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from .paths import ultron_home

STORE_NAME = "permissions.json"
SCHEMA_VERSION = 1

# Risk levels are deliberately coarse: anything that can leak, destroy or
# impersonate the user is "high"; anything that only reads locally is "low".
LOW, MEDIUM, HIGH = "low", "medium", "high"


@dataclass(frozen=True)
class Permission:
    id: str
    title_pl: str
    title_en: str
    why_pl: str
    why_en: str
    risk: str
    group: str


# Order matters: onboarding shows them in this order, riskiest last.
CATALOG: List[Permission] = [
    Permission(
        "system.read",
        "Odczyt stanu urządzenia",
        "Read device state",
        "Bateria, CPU, RAM, dysk, lista procesów — żeby odpowiadać na pytania "
        "o komputer i ostrzegać, gdy coś zajmuje całą pamięć.",
        "Battery, CPU, RAM, disk and the process list — to answer questions "
        "about the machine and warn you when something is eating all memory.",
        LOW,
        "device",
    ),
    Permission(
        "files.read",
        "Przeglądanie plików",
        "Browse files",
        "Lista folderów, wyszukiwanie i czytanie plików, których sam wskażesz. "
        "Czytanie obejmuje dokumenty tekstowe, CSV i JSON.",
        "List folders, search, and read the files you point at. Reading covers "
        "text documents, CSV and JSON.",
        MEDIUM,
        "files",
    ),
    Permission(
        "files.write",
        "Tworzenie i edycja plików",
        "Create and edit files",
        "Zapisywanie nowych plików, przenoszenie, kopiowanie i porządkowanie "
        "folderów na Twoje polecenie.",
        "Write new files, move, copy and tidy folders when you ask.",
        MEDIUM,
        "files",
    ),
    Permission(
        "files.delete",
        "Usuwanie plików",
        "Delete files",
        "Usuwanie plików — domyślnie do kosza, nie trwale. Bez tego Ultron "
        "odmówi kasowania i poprosi Cię o zrobienie tego ręcznie.",
        "Delete files — to the trash by default, not permanently. Without it "
        "Ultron refuses to delete and asks you to do it yourself.",
        HIGH,
        "files",
    ),
    Permission(
        "network.read",
        "Dostęp do sieci",
        "Network access",
        "Sprawdzanie łączności, DNS, publiczne IP i pobieranie stron, które "
        "podasz (np. kursy walut). Wychodzące połączenia HTTPS.",
        "Connectivity checks, DNS, public IP, and fetching pages you name "
        "(currency rates, for example). Outgoing HTTPS.",
        MEDIUM,
        "network",
    ),
    Permission(
        "network.lan",
        "Skan sieci lokalnej",
        "Scan the local network",
        "Wykrywanie urządzeń w Twoim Wi-Fi, żeby połączyć telefon z komputerem "
        "i pokazać, co jest w sieci. Tylko Twoja podsieć.",
        "Discover devices on your Wi-Fi so the phone and the computer can find "
        "each other. Your subnet only.",
        MEDIUM,
        "network",
    ),
    Permission(
        "apps.launch",
        "Uruchamianie aplikacji",
        "Launch applications",
        "Otwieranie programów, stron i folderów: „otwórz Spotify”, „pokaż "
        "Pobrane”.",
        "Open programs, sites and folders: “open Spotify”, “show Downloads”.",
        MEDIUM,
        "apps",
    ),
    Permission(
        "apps.control",
        "Sterowanie oknami",
        "Control windows",
        "Przełączanie i zamykanie okien, żeby uporządkować pulpit na polecenie.",
        "Switch and close windows to tidy the desktop on request.",
        HIGH,
        "apps",
    ),
    Permission(
        "screen.capture",
        "Zrzuty ekranu (wizja)",
        "Screen capture (vision)",
        "Robienie zrzutu ekranu, gdy zapytasz „co mam na ekranie”. Zrzut trafia "
        "do modelu i nigdzie indziej. Włącznik jest w interfejsie.",
        "Take a screenshot when you ask “what is on my screen”. It goes to the "
        "model and nowhere else. There is an on/off switch in the UI.",
        HIGH,
        "vision",
    ),
    Permission(
        "camera.capture",
        "Kamera (wizja)",
        "Camera (vision)",
        "Robienie zdjęcia z kamery, gdy zapytasz „co mam przed sobą”. Jedno "
        "zdjęcie na pytanie; trafia do modelu i nigdzie indziej. Osobna zgoda "
        "od zrzutu ekranu — to inne ryzyko.",
        "Take a photo from the webcam when you ask “what is in front of me”. "
        "One photo per question; it goes to the model and nowhere else. "
        "Separate from screen capture — it is a different risk.",
        HIGH,
        "vision",
    ),
    Permission(
        "clipboard",
        "Schowek",
        "Clipboard",
        "Wklejanie i odczytywanie schowka, żeby przenieść tekst bez "
        "przepisywania.",
        "Paste and read the clipboard so text moves without retyping.",
        MEDIUM,
        "device",
    ),
    Permission(
        "notify",
        "Powiadomienia",
        "Notifications",
        "Wysyłanie powiadomień systemowych: przypomnienia, koniec zadania, "
        "przerwa na rozciąganie.",
        "System notifications: reminders, task finished, time to stretch.",
        LOW,
        "device",
    ),
    Permission(
        "input.control",
        "Sterowanie klawiaturą i myszą",
        "Control keyboard and mouse",
        "Wykonywanie kliknięć i pisanie za Ciebie. Najszersze uprawnienie w "
        "aplikacji — każde działanie jest zapisywane w dzienniku audytu.",
        "Clicking and typing on your behalf. The broadest permission in the "
        "app — every action is written to the audit log.",
        HIGH,
        "automation",
    ),
    Permission(
        "shell.run",
        "Uruchamianie poleceń",
        "Run shell commands",
        "Uruchamianie komend systemowych, gdy poprosisz o coś, czego nie da "
        "się zrobić inaczej. Komendy są widoczne przed wykonaniem.",
        "Run system commands when you ask for something nothing else can do. "
        "Commands are shown before they run.",
        HIGH,
        "automation",
    ),
]

BY_ID: Dict[str, Permission] = {p.id: p for p in CATALOG}

# Low-risk grants that onboarding pre-selects, so a first run is not a wall of
# checkboxes. Everything else starts off and is one click away.
PRESELECTED = {"system.read", "files.read", "network.read", "notify", "apps.launch"}


class PermissionDenied(RuntimeError):
    """Raised when a capability needs a grant the user has not given."""

    def __init__(self, permission: str, *, reason: str = "") -> None:
        self.permission = permission
        info = BY_ID.get(permission)
        if info is None:
            super().__init__(f"Unknown permission {permission!r}.")
            self.permission = permission
            return
        self.title_pl = info.title_pl
        self.title_en = info.title_en
        self.needs_onboarding = False
        hint = (
            f"Brakuje zgody „{info.title_pl}”. Ten krok wymaga dostępu do tej "
            f"czynności. Włącz ją w Ustawienia → Uprawnienia w Ultronie albo "
            f"wpisz w terminalu: ultron permissions grant {info.id}."
            if _polish_default()
            else f"The “{info.title_en}” permission is not granted. Enable it in "
            f"Ultron's Settings → Permissions, or run: ultron permissions grant {info.id}."
        )
        super().__init__(reason or hint)


class PermissionStore:
    """The consent record. One JSON file, small enough to read on every call."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else ultron_home() / STORE_NAME

    # ── state ───────────────────────────────────────────────────────────
    def _read(self) -> Dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass
        return {}

    def _write(self, data: Dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    @property
    def asked(self) -> bool:
        return bool(self._read().get("understood"))

    def granted(self) -> List[str]:
        rows = self._read().get("granted") or {}
        return sorted(pid for pid, value in rows.items() if value)

    def revoked(self) -> List[str]:
        return sorted((self._read().get("revoked") or {}).keys())

    def has(self, permission: str) -> bool:
        return bool((self._read().get("granted") or {}).get(permission))

    def pending(self) -> List[Permission]:
        """Everything in the catalog the user has not decided on yet."""
        decided = set(self.granted()) | set(self.revoked())
        return [p for p in CATALOG if p.id not in decided]

    # ── mutation ────────────────────────────────────────────────────────
    def grant(self, permission: str) -> None:
        if permission not in BY_ID:
            raise KeyError(f"unknown permission {permission!r}")
        data = self._read()
        data.setdefault("granted", {})[permission] = time.time()
        (data.get("revoked") or {}).pop(permission, None)
        data["version"] = SCHEMA_VERSION
        self._write(data)

    def revoke(self, permission: str) -> None:
        if permission not in BY_ID:
            raise KeyError(f"unknown permission {permission!r}")
        data = self._read()
        data.setdefault("revoked", {})[permission] = time.time()
        (data.get("granted") or {}).pop(permission, None)
        data["version"] = SCHEMA_VERSION
        self._write(data)

    def grant_all(self) -> List[str]:
        for permission in BY_ID:
            self.grant(permission)
        self._write({**self._read(), "understood": time.time()})
        return self.granted()

    def apply(self, granted_ids: List[str], *, understood: bool = True) -> Dict[str, List[str]]:
        """Store one onboarding decision: the chosen set, plus an explicit refusal
        for everything else, so it is never asked again."""
        chosen = [pid for pid in granted_ids if pid in BY_ID]
        data = self._read()
        now = time.time()
        data["granted"] = {pid: now for pid in chosen}
        data["revoked"] = {pid: now for pid in BY_ID if pid not in chosen}
        data["version"] = SCHEMA_VERSION
        if understood:
            data["understood"] = now
        self._write(data)
        return {"granted": sorted(chosen), "revoked": sorted(data["revoked"])}

    def reset(self) -> None:
        """Forget everything — onboarding runs again."""
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    # ── checks ──────────────────────────────────────────────────────────
    def require(self, permission: str) -> None:
        if self.has(permission):
            return
        exc = PermissionDenied(permission)
        exc.needs_onboarding = not self.asked
        raise exc

    def summary(self) -> Dict[str, object]:
        return {
            "asked": self.asked,
            "granted": self.granted(),
            "revoked": self.revoked(),
            "pending": [p.id for p in self.pending()],
            "catalog": [
                {
                    "id": p.id,
                    "title_pl": p.title_pl,
                    "title_en": p.title_en,
                    "why_pl": p.why_pl,
                    "why_en": p.why_en,
                    "risk": p.risk,
                    "group": p.group,
                    "state": "granted" if self.has(p.id) else ("revoked" if p.id in self.revoked() else "pending"),
                }
                for p in CATALOG
            ],
        }


def _polish_default() -> bool:
    """Polish messages when the machine is Polish, English otherwise."""
    try:
        from .config import Settings  # local import: avoids a cycle at module load

        return getattr(Settings.load(), "language", "pl") == "pl"
    except Exception:
        return True


_default: Optional[PermissionStore] = None


def store() -> PermissionStore:
    """Process-wide store; tests inject their own via ``use_store``."""
    global _default
    if _default is None:
        _default = PermissionStore()
    return _default


def use_store(instance: Optional[PermissionStore]) -> None:
    global _default
    _default = instance


def require(permission: str) -> None:
    store().require(permission)
