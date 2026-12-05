"""Does this request need a plan, or one skill call?

The planner in :mod:`ultron.planner` is good at executing a plan and says
nothing about *when* to make one. Today that decision belongs entirely to the
model: it may call ``ultron_plan``, or it may plod through a five-part request
one tool call at a time until the budget runs out on part two. Brahma solves
this with an "omni planner" that recognises goals by regex and dispatches to
hard-coded subsystems; ours is deliberately the other way round. This module
does not decide *what* the steps are, only whether the request is shaped like
something that has steps.

The signals are the ones a person would use reading the sentence:

* **Conjunctions.** "unzip the archive **and** rename the files **and** move
  them to Documents" is three actions. "read and summarise" is one.
* **Sequencing words.** "after", "then", "next", "once", "for each" — these
  say one action depends on another, which is exactly what a DAG is for.
* **Conditionals.** "if any file is older than a month, delete it" cannot be a
  single call: the second half needs the first half's result.
* **Quantified iteration.** "every", "each", "all the" imply a loop over
  unknown-length input.
* **Length.** A very long request is usually several requests. This is the
  weakest signal and is weighted as such.

Crucially it is a **score with a reason**, not a boolean. A caller can print
why it suggested a plan, a test can assert the reason, and the model can be
told "this looks like four steps" instead of being silently overruled. Nothing
here blocks anything: a high score is a suggestion passed into the prompt.

The distinction that matters in practice: a *single* verb with a complicated
object ("find every PDF bigger than 10 MB in Downloads that mentions invoices")
is one search with filters, not a plan. Counting conjunctions alone would get
that wrong, so a clause is only counted when it has its own verb.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Sequence, Tuple

#: Score at or above which a plan is worth proposing. Tuned so that a two-part
#: sentence with a sequence word qualifies, and a long single action does not.
PLAN_THRESHOLD = 4

# Words that join two clauses which each do something. Matching these alone is
# not enough — see `_verbs_in` — because "salt and pepper" is not two actions.
_CONJUNCTIONS = ("i", "oraz", "a potem", "potem", "nastepnie", "następnie", "and", "then", "next")

# Words that make the second action depend on the first one's result.
_SEQUENCE = (
    "po tym",
    "potem",
    "nastepnie",
    "następnie",
    "w koncu",
    "w końcu",
    "na koniec",
    "after that",
    "afterwards",
    "then",
    "once ",
    "first ",
    "najpierw",
    "krok po kroku",
    "step by step",
)

# A conditional half cannot be a separate call without the first half's output.
_CONDITIONAL = ("jesli", "jeśli", "jezeli", "if ", "when ", "gdy ", "kiedy ", "unless ", "chyba ze", "chyba że")

# Iteration over input whose length is unknown until the first step runs.
_ITERATION = (
    "kazdy",
    "każdy",
    "kazda",
    "każda",
    "kazde",
    "każde",
    "wszystkie",
    "wszystkich",
    "dla kazdego",
    "dla każdego",
    "each",
    "every",
    "for each",
    "all the",
    "per ",
)

# Imperative verbs that mark a clause as doing something. Short and open — it
# exists only to tell "clean and rename" from "black and white".
_VERBS = (
    "otworz",
    "otwórz",
    "uruchom",
    "odpal",
    "wlacz",
    "włącz",
    "wylacz",
    "wyłącz",
    "znajdz",
    "znajdź",
    "szukaj",
    "przenies",
    "przenieś",
    "skopiuj",
    "usun",
    "usuń",
    "zmien",
    "zmień",
    "zmianuj",
    "wyslij",
    "wyślij",
    "zapisz",
    "przeczytaj",
    "pokaz",
    "pokaż",
    "sprawdz",
    "sprawdź",
    "posprzataj",
    "posprzątaj",
    "zorganizuj",
    "posortuj",
    "poukladaj",
    "pouktadaj",
    "poukładaj",
    "posegreguj",
    "pogrupuj",
    "powiedz",
    "pokaz",
    "pokaż",
    "przygotuj",
    "opisz",
    "zreferuj",
    "przeniosles",
    "przeniosłeś",
    "zrobiles",
    "zrobiłeś",
    "oszczedziles",
    "oszczędziłeś",
    "zarchiwizuj",
    "rozpakuj",
    "spakuj",
    "wypakuj",
    "stworz",
    "stwórz",
    "zrob",
    "zrób",
    "napisz",
    "podsumuj",
    "streść",
    "streść",
    "przetlumacz",
    "przetłumacz",
    "pobierz",
    "zainstaluj",
    "wyczysc",
    "wyczyść",
    "zmierz",
    "sprawdz",
    "open",
    "launch",
    "run",
    "close",
    "find",
    "search",
    "move",
    "copy",
    "delete",
    "remove",
    "rename",
    "create",
    "make",
    "write",
    "read",
    "summarise",
    "summarize",
    "send",
    "save",
    "check",
    "clean",
    "archive",
    "unzip",
    "zip",
    "download",
    "install",
    "convert",
    "translate",
    "measure",
    "list",
    # English equivalents of the Polish verbs above. Without these, English
    # scored zero on the same three-step request — the detector worked, in one
    # language, which is worse than not having it.
    "prepare",
    "email",
    "mail",
    "clean",
    "sort",
    "tell",
    "organise",
    "organize",
    "group",
    "report",
    "describe",
    "then",
    "after",
    "also",
    "print",
)


def _fold(text: str) -> str:
    """Lowercase and strip diacritics, so one rule set serves both languages."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@dataclass
class Assessment:
    """How much this request looks like a job for a plan, and why."""

    score: int
    reasons: List[str] = field(default_factory=list)
    clauses: int = 0
    action_clauses: int = 0
    words: int = 0

    @property
    def wants_plan(self) -> bool:
        return self.score >= PLAN_THRESHOLD

    def explain(self, lang: str = "pl") -> str:
        """One line a person could read, or that can go into a prompt.

        No bare digits: "three actions" reads like English, "3 actions" reads
        like a debug log, and this string can end up in the interface.
        """
        if not self.reasons:
            return "to wygląda na jedno działanie" if lang == "pl" else "this looks like a single action"
        words = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}
        readable = []
        for reason in self.reasons:
            if reason.endswith(" actions"):
                count = int(reason.split()[0])
                readable.append(f"{words.get(count, str(count))} actions")
            elif reason == "2 actions":
                readable.append("two actions")
            else:
                readable.append(reason)
        joined = ", ".join(readable)
        if lang == "pl":
            return f"to wygląda na kilka kroków ({joined})"
        return f"this looks like several steps ({joined})"

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "threshold": PLAN_THRESHOLD,
            "wants_plan": self.wants_plan,
            "reasons": list(self.reasons),
            "clauses": self.clauses,
            "action_clauses": self.action_clauses,
            "words": self.words,
        }


# Splitting a sentence into clauses. Punctuation first, then the conjunctions
# that join two independent actions. Order matters: "a potem" must be consumed
# before the bare "potem" inside it.
_SPLIT = re.compile(
    r"\s*(?:;|,\s*|\.\s+|\ba potem\s+|\bpotem\s+|\bnastepnie\s+|\bnastępnie\s+"
    r"|\bi\s+|\boraz\s+|\band\s+|\bthen\s+|\bnext\s+)\s*"
)


def _verbs_in(clause: str) -> int:
    """How many imperative verbs this clause starts with or contains.

    A clause counts as an action only if it names a verb. That is what keeps
    "salt and pepper" and "read and summarise this file" from both looking like
    two steps.
    """
    folded = _fold(clause).strip()
    if not folded:
        return 0
    found = 0
    for verb in _VERBS:
        # Word boundary at the start: the verb must begin a token, so "delete"
        # does not match inside "deleted".
        if re.search(r"(?:^|\s)" + re.escape(verb) + r"(?:\s|$)", folded):
            found += 1
    return found


# Verbs that read or filter without changing anything. Used with an iteration
# word they describe a result set ("find every PDF...") rather than a loop.
_READ_ONLY_VERBS = (
    "znajdz",
    "znajdź",
    "szukaj",
    "pokaz",
    "pokaż",
    "sprawdz",
    "sprawdź",
    "list",
    "find",
    "search",
    "show",
    "check",
    "read",
    "przeczytaj",
)


def _iterates_over_items(folded: str) -> bool:
    """True when an iteration word is paired with a verb that changes things.

    A purely read-only verb with "every"/"each" is a query. A mutating verb
    with the same word is a loop over unknown-length input, which is what a
    plan exists to handle.
    """
    if not any(word in folded for word in _ITERATION):
        return False
    mutating = [
        verb
        for verb in _VERBS
        if verb not in _READ_ONLY_VERBS
        and re.search(r"(?:^|\s)" + re.escape(verb) + r"(?:\s|$)", folded)
    ]
    return bool(mutating)


def assess(message: str) -> Assessment:
    """Score a request for how much it looks like it needs a plan.

    Pure and cheap: no I/O, no model, safe to call on every turn. The result is
    a suggestion, never a gate.
    """
    if not message or not message.strip():
        return Assessment(score=0, words=0)

    folded = _fold(message)
    words = len(folded.split())
    clauses = [c for c in _SPLIT.split(message) if c and c.strip()]
    action_clauses = sum(1 for c in clauses if _verbs_in(c) > 0)

    score = 0
    reasons: List[str] = []

    # Several clauses that each do something. Two is normal English; three or
    # more is a task list typed as a sentence.
    if action_clauses >= 3:
        score += 4
        reasons.append(f"{action_clauses} actions")
    elif action_clauses == 2:
        # Two clauses that each name a verb are usually two steps: "prepare the
        # report and email it to me" cannot be one call. Weighted to reach the
        # threshold on its own, because waiting for a third clause means the
        # common two-step request is the one that gets planned ad hoc.
        score += 4
        reasons.append("2 actions")

    for word in _SEQUENCE:
        if word in folded:
            score += 2
            reasons.append("sequenced")
            break

    for word in _CONDITIONAL:
        if word in folded:
            score += 4
            reasons.append("conditional")
            break

    # Iteration is a plan signal only when the verb acts *on* each item.
    # "delete every file older than a month" is a loop. "find every PDF that
    # mentions invoices" is one search with a filter: the iteration word is
    # describing the result set, not asking for one action per item. Treating
    # both alike is how a detector becomes noise.
    if _iterates_over_items(folded):
        score += 4
        reasons.append("repeats over a list")

    # Length alone is weak evidence, deliberately: a detailed one-line command
    # is still one command.
    if words >= 45:
        score += 2
        reasons.append("long")
    elif words >= 30:
        score += 1
        reasons.append("longish")

    return Assessment(
        score=score,
        reasons=reasons,
        clauses=len(clauses),
        action_clauses=action_clauses,
        words=words,
    )


_POLISH_MARKERS = ("ą", "ć", "ę", "ł", "ń", "ó", "ś", "ź", "ż")


def guess_language(message: str) -> str:
    """Which language to word the hint in, from the message alone.

    Polish has letters English does not, and a handful of very common Polish
    function words have no English homograph. Two signals are enough for the
    one sentence this controls; guessing wrong costs a hint in the other
    language, which every model reads anyway.
    """
    lowered = (message or "").lower()
    if any(marker in lowered for marker in _POLISH_MARKERS):
        return "pl"
    words = set(re.findall(r"[a-z]+", _fold(lowered)))
    if words & {"nie", "jest", "sie", "oraz", "ktory", "ktora", "pliki", "plik", "foldery"}:
        return "pl"
    return "en"


def hint(message: str, lang: str = "pl") -> str:
    """A sentence to put in front of the model when a plan is worth proposing.

    Empty when the request is simple, so a one-line command pays nothing.
    """
    result = assess(message)
    if not result.wants_plan:
        return ""
    if lang == "pl":
        return (
            f"Uwaga: {result.explain('pl')}. Jeżeli to prawda, użyj narzędzia "
            "ultron_plan i podaj kroki z zależnościami, zamiast wywoływać narzędzia po kolei."
        )
    return (
        f"Note: {result.explain('en')}. If that is right, use the ultron_plan tool "
        "and give the steps with their dependencies instead of calling tools one by one."
    )


def describe() -> List[Tuple[str, Sequence[str]]]:
    """What this module looks for — for `ultron doctor` and for tests."""
    return [
        ("sequence", _SEQUENCE),
        ("conditional", _CONDITIONAL),
        ("iteration", _ITERATION),
        ("verbs", _VERBS),
    ]
