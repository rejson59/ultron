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


# ── the everyday three ──────────────────────────────────────────────────
# "pogoda w Krakowie" -> Krakowie. Folding removes the capital that would
# otherwise help tell a place from an ordinary word, so the boundary has to be
# punctuation or a known preposition instead of letter case.
_LETTER = "a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ"
_PLACE_AFTER = re.compile(
    # Matched against the original (not the folded copy) so the captured city
    # keeps its diacritics: "we Wrocławiu" must not become "we wroclawiu", and
    # a slice across a fold is how it once became "wroc".
    rf"(?:pogoda|pogodę|pogode|weather|forecast)\s+(?:w|we|in|na|dla|for)\s+"
    rf"([{_LETTER}][{_LETTER}\-]{{1,30}}(?:\s+[{_LETTER}][{_LETTER}\-]{{1,30}})?)",
    re.IGNORECASE,
)
#: Words that are time or grammar, not a place name. Without this list "pogoda
#: na jutro" reaches the weather skill with a city called "jutro".
_NOT_A_PLACE = {
    "jutro", "dzis", "dzisiaj", "dzien", "dni", "tydzien", "weekend", "rano",
    "wieczor", "poludnie", "teraz", "dzien", "today", "tomorrow", "tonight",
    "week", "weekend", "morning", "evening", "here", "tutaj", "mnie", "niego",
    "pogode", "pogoda", "weather", "forecast", "prognoze", "prognoza", "jaka",
    "jaki", "jak", "jest", "bedzie", "the", "my", "miejscu", "okolicy",
}

# "wyszukaj w sieci X" / "co to jest X" -> X
_SEARCH_HEAD = re.compile(
    r"^(?:(?:wyszukaj|poszukaj|sprawdz|znajdz)\b(?:\s+(?:w|na)\s+(?:sieci|internecie|necie|wikipedii|online))?|"
    r"(?:search|look up|check)\b(?:\s+(?:the web|online|the internet|wikipedia))?(?:\s+for)?)\s*",
    re.I,
)
_QUESTION_HEAD = re.compile(
    r"^(?:co to (?:jest|bylo|sa)\s+|kto to (?:jest|byl|byla|sa)\s+|co to za\s+|"
    r"kiedy (?:sie )?(?:urodzil|urodzila|zmarl|zmarla|powstal|powstala)(?:a|y|o)?(?: sie)?\s+|"
    r"what (?:is|was) (?:a |an |the )?|who (?:is|was) (?:a |an |the )?)",
    re.I,
)

def _percent(text: str) -> Optional[int]:
    """The number in "ustaw głośność na 30%", or None when there is none."""
    match = re.search(r"(\d{1,3})\s*(?:%|procent|percent)?", _strip(text))
    if not match:
        return None
    value = int(match.group(1))
    return max(0, min(100, value))


_CALENDAR_TITLE = re.compile(r"^[^:]{0,40}:\s*(.{2,120})$")


def _search_query(text: str) -> str:
    """The thing to look up, without the words that asked for the lookup.

    Strip the question form first: "co to jest X" and "wyszukaj w sieci X" both
    end in X, but only one of them has the verb in front of the subject.
    """
    raw = text.strip(" .!?")
    for pattern in (_QUESTION_HEAD, _SEARCH_HEAD):
        rest = pattern.sub("", text).strip(" .!?")
        if rest != raw:
            return rest
    # The heads are written folded, but arguments arrive un-folded: "kto to
    # był" has a diacritic the pattern does not. Fold only to *find* the head,
    # then strip the same number of characters from the original.
    folded = _strip(text)
    for pattern in (_QUESTION_HEAD, _SEARCH_HEAD):
        match = pattern.match(folded)
        if not match:
            continue
        cut = len(folded) - len(folded[match.end():])
        return text.strip()[cut:].strip(" .!?")
    return raw


_SEARCH_QUESTION = re.compile(
    r"^(?:co to jest\s+|kto to jest\s+|kto to byl\s+|co to za\s+|"
    r"kiedy (?:sie )?(?:urodzil|urodzila|zmarl|zmarla|powstal|powstala)(?:a|y|o)?(?: sie)?\s+|"
    r"what is\s+|who (?:is|was)\s+|"
    r"(?:when|where) (?:was|is) .{2,60} (?:born|built|founded)\s*)"
)
_SEARCH_VERB = re.compile(
    r"^(?:(?:wyszukaj|poszukaj|znajdz)\b(?:\s+(?:w|na)\s+(?:sieci|internecie|necie|wikipedii|online))?|"
    r"sprawdz\b(?:\s+(?:w|na)\s+(?:sieci|internecie|necie|wikipedii))|"
    r"(?:search|look up)\b(?:\s+(?:the web|online|the internet|wikipedia))?(?:\s+for)?)"
)

def _weather_place(text: str) -> str:
    """The city in a weather question, or empty when the match caught a time.

    "pogoda na jutro" matches the place pattern with "jutro" in the slot; the
    list below is what tells a place from a day. Without it the skill would ask
    open-meteo for the weather in a city called Tomorrow, get a 400, and report
    a network failure that reads like the user's fault.
    """
    folded = _strip(text)
    match = _PLACE_AFTER.search(text) or _PLACE_AFTER.search(folded)
    if not match:
        return ""
    candidate = match.group(1).strip(" .!?")
    first = _strip(candidate).split()[0] if candidate.split() else ""
    return "" if first in _NOT_A_PLACE else candidate


#: The verbs that mean "put this in the calendar". One list, used two ways: to
#: find the rule and to strip the verb before splitting — two copies would
#: drift and the strip would silently stop matching the rule.
_CALENDAR_ADD = re.compile(
    r"^(?:zaplanuj|dodaj do kalendarza|zapisz w kalendarzu|umow(?: mnie)?|"
    r"add (?:an? )?event|schedule)\s+",
    re.I,
)
_TIME_TAIL = re.compile(
    r"(?:jutro|dzis|dzisiaj|tomorrow|today|w (?:piatek|poniedzialek|wtorek|srode|czwartek|sobote|niedziele)|"
    r"o (?:[0-9]{1,2}[:.][0-9]{2})|[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}[:.][0-9]{2})",
    re.I,
)


def _calendar_add_args(text: str) -> Dict[str, Any]:
    """Split "zaplanuj Dentysta jutro 15:00" into a title and a time.

    Conservative on purpose: no recognisable time means an empty ``when`` and
    the skill asks again with an example. Guessing an hour for someone else's
    dentist appointment is worse than one more question.

    The verb is removed from the *original* text (by matching its folded form
    and cutting the same span), so "umów mnie na kawę" is stored with its ó and
    its capital K rather than as the search key it happens to fold into.
    """
    folded = _strip(text)
    match = _CALENDAR_ADD.match(folded)
    body = text[match.end():] if match else text
    # "umów mnie na kawę" -> the on/to is part of the request, not the title.
    body = re.sub(r"^na\s+", "", body.strip(), flags=re.I)
    # "umów mnie na kawę" -> the verb swallows "mnie" but not "na"; anything
    # still starting with a bare "na" after a previous strip is the same word.
    body = re.sub(r"^na\s+", "", body, flags=re.I)
    body = body.strip(" .!?")
    if not body:
        return {"action": "add", "title": "", "when": ""}

    folded_body = _strip(body)
    found = _TIME_TAIL.search(folded_body)
    if not found:
        return {"action": "add", "title": body, "when": ""}
    title = body[: found.start()].strip(" ,.:-")
    when = body[found.start():].strip(" ,.:-")
    if not title:
        return {"action": "add", "title": "", "when": when}
    return {"action": "add", "title": title, "when": when}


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
        # A named network ("w sieci", "online") is never a local file, so the
        # explicit web forms are excluded here and reach the search rule below.
        pattern=re.compile(
            r"^(?:znajdz|wyszukaj|poszukaj|find|search for|look for)"
            r"(?!\s+(?:w|na)\s+(?:sieci|internecie|necie|wikipedii|online))"
            r"(?!\s+(?:the )?(?:web|internet)\b)\s+(?!na ekranie)"
        ),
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
    # ── the chips on the welcome screen ─────────────────────────────────
    # Every chip that ships on the first screen must reach a rule. Four of them
    # did not: "sprawdź komputer", "co zajmuje dysk", "co potrafisz" and "ustaw
    # głośność" were buttons that filled the input and then did nothing, on the
    # one screen a new user sees before anything else works. A button that
    # looks clickable and does nothing is worse than no button, so the rule is
    # now tested against the chip list itself.
    Route(
        skill="system_control",
        pattern=re.compile(r"(?:sprawdz|pokaz|co z).{0,12}(?:komputer|maszyn|system)|system health|check (?:the )?(?:machine|system)|diagnostyka"),
        args=lambda text: {"action": "snapshot"},
        description="machine health check",
        requires=["system.read"],
    ),
    Route(
        skill="space",
        pattern=re.compile(r"co (?:zajmuje|zapelnia|wazy) (?:dysk|miejsce|dysk twardy)|what is filling (?:my )?(?:disk|space)|ile miejsca (?:zajmuje|zostalo)"),
        args=lambda text: {"path": "", "files": False, "limit": 10},
        description="what is filling the disk",
        requires=["files.read"],
    ),
    Route(
        skill="capabilities",
        pattern=re.compile(r"co potrafisz|czego potrafisz|what can you do|jakie masz umiejetnosci|twoje mozliwosci"),
        args=lambda text: {},
        description="what it can do",
    ),
    Route(
        skill="sound_and_screen",
        pattern=re.compile(r"(?:ustaw|zmien|podglos|scisz|wycisz).{0,14}(?:glosnosc|volume)|volume (?:up|down)|glosnosc na|scisz|wycisz"),
        args=lambda text: {
            "target": "mute" if re.search(r"wycisz|scisz|mute", _strip(text)) else "volume",
            "action": "mute" if re.search(r"wycisz|scisz|mute", _strip(text)) else "set",
            "percent": _percent(text) if _percent(text) is not None else 30,
        },
        description="change the volume",
        requires=["apps.control"],
    ),
    # ── the everyday three: weather, calendar, search ───────────────────
    # These are the questions an assistant gets every day, so they must not
    # wait on a model: no model is faster than a rule, and a rule still answers
    # when the model is unreachable or the key is missing.
    #
    # Note the spelling: matching runs on the *folded* text (lowercased, no
    # diacritics), so every pattern here is written the way "pogoda" looks after
    # folding, never "pogodą".
    Route(
        skill="weather",
        pattern=re.compile(
            r"(?:jaka (?:jest |bedzie )?pogoda|co z pogoda|(?:^|[.!?]\s*)pogoda(?:\s|$)|"
            r"czy (?:bedzie |ma )?(?:padac|pada|deszcz)|bedzie padac|prognoza|"
            r"what(?:'s| is) the weather|weather (?:today|tomorrow|in)|will it rain|forecast)"
        ),
        args=lambda text: {
            "place": _weather_place(text),
            "days": 3 if re.search(r"prognoz|forecast|(?:na|on) (?:kilka )?(?:dni|next days)|3 dni|trzy dni", _strip(text)) else 1,
        },
        description="weather question",
        requires=["network.read"],
    ),
    Route(
        skill="calendar",
        pattern=re.compile(
            r"(?:co mam .{0,12}(?:plan|planach|kalendarz|najblizsz)|co jest w kalendarzu|"
            r"pokaz (?:mi )?(?:kalendarz|plan)|plan na (?:dzis|dzisiaj|jutro|tydzien)|"
            r"what(?:'s| is) on my calendar|my (?:calendar|schedule|agenda))"
        ),
        args=lambda text: {"action": "list", "days": 1 if re.search(r"dzis|today", _strip(text)) else 7},
        description="calendar question",
        requires=["files.read"],
    ),
    Route(
        skill="calendar",
        # Adding an event needs a title *and* a time. Requiring both here keeps
        # "zaplanuj wakacje" (a conversation) from being filed as an appointment.
        pattern=re.compile(
            r"^(?:zaplanuj|dodaj do kalendarza|zapisz w kalendarzu|umow(?: mnie)?|"
            r"add (?:an? )?event|schedule)\s+.{2,120}"
            r"(?:\s+(?:jutro|dzis|dzisiaj|tomorrow|today)\b|[0-9]{1,2}[:.][0-9]{2})"
        ),
        args=_calendar_add_args,
        description="add a calendar event",
        requires=["files.write"],
    ),
    # The question form comes before the "wyszukaj" verb form: "wyszukaj X"
    # would otherwise be caught by the file-search rule, and an explicit
    # question ("kto to byl X") is never a file.
    Route(
        skill="web_search",
        pattern=_SEARCH_QUESTION,
        args=lambda text: {"query": _search_query(text)},
        description="answer a factual question",
        requires=["network.read"],
    ),
    Route(
        skill="web_search",
        pattern=_SEARCH_VERB,
        args=lambda text: {"query": _search_query(text)},
        description="look something up",
        requires=["network.read"],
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
        # An empty target or query means the sentence did not contain the thing
        # the rule hoped for. An empty path is different: "what is filling the
        # disk" deliberately scans the default folder, and rejecting it made a
        # chip on the welcome screen a button that did nothing.
        if any(isinstance(v, str) and not v.strip() for k, v in args.items() if k in ("target", "query")):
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
