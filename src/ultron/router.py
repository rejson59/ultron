"""Local routing, so the common case never waits for a model.

Every turn used to cost a full LLM round-trip even when the answer was
mechanical: "how much RAM is free", "open Spotify", "what is on screen". That
is seconds of latency and tokens for something a rule can settle in
microseconds — and on a phone, it is the difference between instant and
"did it hear me?".

This is a **fast path, not a brain**. It only claims a request when the match is
unambiguous; anything unclear falls through to the model exactly as before. The
rule is: a false fall-through costs latency, a false match costs trust, so the
precision target is deliberately high.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Pattern

# Polish and English, because the same user asks in both within one minute.
def _strip(text: str) -> str:
    """Fold case and Polish diacritics, so 'pamięć' and 'pamiec' match."""
    table = str.maketrans(
        "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ",
        "acelnoszzACELNOSZZ",
    )
    return text.translate(table).lower()


def _strip_for_args(text: str) -> str:
    """Lowercase for extractors, keep diacritics so stored text stays readable."""
    return text.lower()


@dataclass
class Route:
    skill: str
    pattern: Pattern[str]
    args: Callable[[str], Dict[str, Any]]
    description: str = ""
    requires: List[str] = field(default_factory=list)


@dataclass
class Hit:
    skill: str
    args: Dict[str, Any]
    rule: str        # the pattern's description, for the event log
    confidence: float


# ── argument extractors ──────────────────────────────────────────────────
_QUOTED = re.compile(r"[\"'„”«»]([^\"'„”«»]{1,200})[\"'„”«»]")
_AFTER = {
    "open": re.compile(r"(?:otworz|uruchom|odpal|wlacz|open|launch|start)\s+(?:mi\s+)?(.{1,80})"),
    "path": re.compile(r"((?:~|/|[a-z]:\\)[^\s]{1,200})", re.I),
    "query": re.compile(r"(?:znajdz|wyszukaj|poszukaj|find|search for|look for)\s+(?:mi\s+)?(.{1,120})"),
    "see": re.compile(r"(?:co (?:jest|mam|widac) na ekranie|co to za blad|zrzut ekranu|what(?:'s| is) on (?:my )?screen|look at (?:the )?screen)"),
    "note": re.compile(r"(?:zapisz notatke|notatka|add a note|note down|zanotuj)\s*[:\-]?\s*(.{1,300})"),
    "clipboard": re.compile(r"(?:skopiuj|copy)\s+(.{1,300})"),
}


def _first(pattern: Pattern[str], text: str) -> str:
    """Return the captured group from the text as written.

    Matching may need the folded form, but the value must come from the
    original — otherwise "kupić kawę" is stored as "kupic kawe".
    """
    match = pattern.search(text)
    if match and match.groups():
        return match.group(1).strip(" .!?")
    folded = _strip(text)
    match = pattern.search(folded)
    if not match or not match.groups():
        return ""
    start, end = match.span(1)
    return text[start:end].strip(" .!?")


_NUMBERS = {
    "dwa": 2, "dwie": 2, "two": 2,
    "trzy": 3, "three": 3,
    "cztery": 4, "four": 4,
    "piec": 5, "five": 5,
}


def _undo_steps(text: str) -> int:
    """How many actions to reverse. Bare "undo" means one."""
    import re as _re

    match = _re.search(r"\b(\d+)\b", text)
    if match:
        return max(1, min(12, int(match.group(1))))
    for word, value in _NUMBERS.items():
        if word in _strip(text):
            return value
    return 1


def _clean_target(raw: str) -> str:
    # "Spotify na moim komputerze" -> "Spotify"
    raw = re.split(r"\s+(?:na|on|w|in)\s+(?:moim\s+|my\s+)?(?:komputerze|telefonie|phone|pc|laptopie)\b", raw)[0]
    return raw.strip(" .!?\"'")


# ── the rules ────────────────────────────────────────────────────────────
RULES: List[Route] = [
    # Undo first: "cofnij to" must never be routed anywhere else, and it is the
    # one command where a wrong match is harmless while a slow one is not.
    Route(
        skill="undo",
        # Anchored at both ends: "cofnij się do poprzedniego rozdziału" is a
        # request to discuss, not to undo, and acting on it would be worse than
        # doing nothing. A command is the whole message, optionally with a
        # number of steps.
        pattern=re.compile(
            r"^(?:cofnij(?:\s+(?:to|ostatnie))?|przywroc|undo(?:\s+(?:that|last))?|revert)"
            r"(?:\s+(?:\d+|dwa|dwie|trzy|cztery|piec|two|three|four|five))?\s*[.!?]*$"
        ),
        args=lambda text: {"steps": _undo_steps(text)},
        description="undo the last action",
    ),
    Route(
        skill="system_control",
        pattern=re.compile(
            r"^(?:ile\b.{0,24}(?:ram\w*|pamieci)|"
            r"pokaz (?:ram|pamiec|procesy)|"
            r"(?:how much (?:ram|memory|cpu) (?:do i|have|is|free|left)|show me the (?:ram|memory|processes)|"
            r"what(?:'s| is) my (?:ram|memory|cpu))|uzycie (?:cpu|procesora)|"
            r"(?:co )?(?:zre|zjada|obciaza) (?:pamiec|ram|cpu|procesor))\b"
        ),
        args=lambda text: {"action": "free_memory" if re.search(r"woln|free|zre|zjada|obciaz", text) else "snapshot"},
        description="system memory / cpu question",
        requires=["system.read"],
    ),
    Route(
        skill="system_control",
        pattern=re.compile(r"(?:poziom|stan|ile).{0,12}bateri|battery (?:level|status)|na ladowarce|charging\b"),
        args=lambda text: {"action": "snapshot"},
        description="battery question",
        requires=["system.read"],
    ),
    Route(
        skill="workspace",
        # The watcher offers exactly this sentence ("zapisz stan pracy"), so it
        # has to mean something when the user says it back. Restoring is left to
        # the model: "which workspace, and open it?" needs a name and a decision.
        pattern=re.compile(
            r"zapisz (?:mi )?(?:ten )?stan(?: pracy)?|"
            r"zapisz (?:gdzie|co) (?:jest|mam) otwart|save (?:my )?workspace|"
            r"save (?:my )?state\b"
        ),
        args=lambda text: {"action": "save", "name": "auto"},
        description="save the current working set",
        requires=["files.write"],
    ),
    Route(
        skill="workspace",
        pattern=re.compile(r"(?:pokaz|jakie) (?:sa )?(?:zapisane )?stany pracy|list workspaces"),
        args=lambda text: {"action": "list"},
        description="list saved workspaces",
        requires=["files.read"],
    ),
    Route(
        skill="net_scan",
        pattern=re.compile(r"(?:jakie )?(?:ip|adres ip)|moj adres|co jest w (?:mojej )?(?:sieci|wifi)|"
                           r"kto jest w (?:wifi|sieci)|scan (?:the )?network|what(?:'s| is) on my (?:wifi|network)|"
                           r"jakie urzadzenia"),
        args=lambda text: {"deep": bool(re.search(r"skan|scan|urzedzenia|devices|kto", text))},
        description="network / ip question",
        requires=["network.read"],
    ),
    Route(
        skill="app_launch",
        pattern=re.compile(r"^(?:otworz|uruchom|odpal|wlacz|open|launch|start)\s+(?!notatk|plik|folder)"),
        args=lambda text: {"target": _clean_target(_first(_AFTER["open"], text) or text)},
        description="open an application or site",
        requires=["apps.launch"],
    ),
    Route(
        skill="file_organize",
        pattern=re.compile(r"(?:po)?sprzataj|uporzadkuj|pouladaj|poukladaj|ogarnij|organise|organize|tidy|clean up\s+"
                           r"(?:mi\s+)?(?:folder|pliki|pobrane|downloads|desktop|pulpit)?"),
        args=lambda text: {
            "folder": _first(re.compile(r"(?:(?:w|in)\s+)?((?:~|/|[a-z]:\\)[^\s]{1,200})", re.I), text) or "",
            "dry_run": not bool(re.search(r"(?:zrob to|naprawde|apply|for real|do it)", _strip(text))),
        },
        description="tidy a folder",
        requires=["files.write"],
    ),
    Route(
        skill="file_search",
        pattern=re.compile(r"^(?:znajdz|wyszukaj|poszukaj|find|search for|look for)\s+(?!na ekranie)"),
        args=lambda text: {"query": _first(_AFTER["query"], text)},
        description="find a file",
        requires=["files.read"],
    ),
    Route(
        skill="file_read",
        pattern=re.compile(r"^(?:przeczytaj|pokaz|otworz|read|show)\s+(.{1,200}\.(?:txt|md|json|csv|log|py|ya?ml))"),
        args=lambda text: {"path": _first(re.compile(r"((?:~|/|[a-z]:\\)?[^\s]{1,200}\.(?:txt|md|json|csv|log|py|ya?ml))", re.I), text)},
        description="read a text file",
        requires=["files.read"],
    ),
    Route(
        skill="screen_look",
        pattern=re.compile(r"(?:co (?:jest|mam|widac) na ekranie|co to za blad|zrzut ekranu|"
                           r"what(?:'s| is) on (?:my )?screen|look at (?:the )?screen|przeczytaj (?:ten )?blad)"),
        args=lambda text: {"question": text},
        description="look at the screen",
        requires=["screen.capture"],
    ),
    Route(
        skill="notebook",
        pattern=re.compile(r"(?:zapisz notatke|zanotuj|notatka|add a note|note down|remember to)\b"),
        args=lambda text: {"action": "add", "text": _first(_AFTER["note"], text) or text},
        description="write a note",
        requires=["files.write"],
    ),
    Route(
        skill="notes_search",
        pattern=re.compile(r"(?:co (?:ci )?mowilem|pamietasz|przypomnij|do you remember|what did i (?:say|tell))"),
        args=lambda text: {"query": text},
        description="search memory",
        requires=["files.read"],
    ),
    Route(
        skill="window_control",
        pattern=re.compile(r"(?:przelacz|pokaz|lista).{0,10}okn|switch to (?:the )?window|list (?:the )?windows|"
                           r"zamknij okno|close (?:the )?window|zminimalizuj|minimi[sz]e"),
        args=lambda text: {
            "action": ("close" if re.search(r"zamknij|close", text) else
                       "minimise" if re.search(r"minimal|minimi", text) else "focus"),
            "title": _first(re.compile(r"(?:okno|window)\s+(?:o nazwie\s+|called\s+)?[\"'„]?([^\"'„”]{1,60})"), text),
        },
        description="window control",
        requires=["apps.control"],
    ),
    Route(
        skill="android_control",
        pattern=re.compile(r"(?:bateria w telefonie|stan telefonu|co jest na (?:moim )?telefonie|phone battery)"),
        args=lambda text: {"action": "device"},
        description="phone telemetry",
        requires=["system.read"],
    ),
]


def route(message: str) -> Optional[Hit]:
    """Return a skill call if the request is unambiguous, else None.

    Matching runs on the folded text (case and diacritics removed), but the
    arguments are extracted from the original message — folding is for finding
    the rule, not for mangling what the user actually said.
    """
    folded = _strip(message)
    for rule in RULES:
        if not rule.pattern.search(folded):
            continue
        args = rule.args(_strip_for_args(message))
        # An extractor that produced nothing usable means the phrasing was not
        # what the pattern hoped for: fall through rather than call with junk.
        if any(isinstance(v, str) and not v.strip() for k, v in args.items() if k in ("target", "path", "query")):
            continue
        target = args.get("target") or ""
        if target and _strip(target).split()[0] in ("otworz", "uruchom", "odpal", "wlacz", "open", "launch", "start"):
            continue          # the verb survived into the argument: not a match we trust
        if args.get("target") in ("", "spotify"):  # keep the common case honest
            pass
        return Hit(skill=rule.skill, args=args, rule=rule.description, confidence=0.95)
    return None


def describe_rules() -> List[Dict[str, Any]]:
    """For `ultron routes` and for tests: what can be answered without a model."""
    return [
        {
            "skill": rule.skill,
            "rule": rule.description,
            "pattern": rule.pattern.pattern[:120],
            "requires": rule.requires,
        }
        for rule in RULES
    ]
