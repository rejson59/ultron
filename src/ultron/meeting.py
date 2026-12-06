"""Turn a transcript into a record of what was decided, not a wall of text.

Brahma's ``meeting_assistant`` records a meeting and summarises it. The
summarising is the interesting part, and it is the part a model does badly on
the things that matter: it writes a pleasant paragraph and drops the two
sentences where somebody agreed to do something by Friday.

So this module works the other way round. It reads a transcript — timestamped or
plain, speakers labelled or not — and extracts the four things a person reads a
meeting record for:

* **decisions** — "we're going with Postgres", "zostajemy przy SQLite"
* **actions** — "I'll send it by Friday", "Marek to sprawdzi"
* **open questions** — "does anyone know if the API is rate limited?"
* **who spoke** — turn counts and share, because a meeting where one person has
  80% of the turns is a different meeting than the transcript suggests

Every extraction is a rule with a visible pattern, so a missed action is a rule
that can be fixed rather than a model that cannot be argued with. The output
says how many candidate lines it looked at, because "I found nothing" and "I
found nothing to look at" are different answers.

It does not join a call, open a microphone, or upload anything. It takes text
and returns a record; the recording side stays in ``ultron.voice``.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

#: A line that commits somebody to something. English and Polish, because a
#: meeting in this project is usually in one of them, and sometimes both.
ACTION_PATTERNS: Sequence[Tuple[str, str]] = (
    (r"\b(?:I'll|I will|we'll|we will|let's)\s+(?P<what>[^.,;]{6,90})", "future-tense commitment"),
    (r"\b(?:I'm going to|I am going to|we're going to)\s+(?P<what>[^.,;]{6,90})", "stated intent"),
    (r"\b(?P<what>[^.,;]{4,60}?)\s+(?:is going to|will)\s+[a-z]{3,}", "third-party assignment"),
    (r"\b(?:zrobię|zrobimy|wyślę|wyślemy|sprawdzę|sprawdzimy|przygotuję|przygotujemy|"
     r"dokończę|dokończymy|napiszę|napiszemy|zadzwonię|zadzwonimy|umówię|umówimy)\b"
     r"(?P<what>[^.,;]{0,80})", "polish first-person commitment"),
    (r"\b(?P<who>[A-ZŻŹĆĄŚĘŁÓŃ][a-ząćęłńóśźż]{2,})\s+(?:to|ma)\s+"
     r"(?:sprawdzi|zrobi|wyśle|przygotuje|dokończy|naprawi|przetestuje)", "polish assignment to a person"),
    (r"\baction item\b[:,]?\s*(?P<what>[^.]{4,120})", "explicit action item"),
)

DECISION_PATTERNS: Sequence[Tuple[str, str]] = (
    (r"\b(?:we|I)(?:'re| are| have decided| decided|'ve decided)\s+(?:going with|to go with|"
     r"using|sticking with)\s+(?P<what>[^.,;]{3,90})", "decision"),
    (r"\b(?:we'll|let's|we will)\s+(?:use|go with|stick with|keep)\s+(?P<what>[^.,;]{3,90})", "decision"),
    (r"\b(?:decision|decided|postanowiliśmy|decyzja|zdecydowaliśmy)\b[:,]?\s*(?P<what>[^.]{4,120})", "stated decision"),
    (r"\b(?:zostajemy przy|idziemy w|wybieramy|bierzemy)\s+(?P<what>[^.,;]{3,90})", "polish decision"),
)

QUESTION_PATTERNS: Sequence[Tuple[str, str]] = (
    (r"(?P<what>[^.!?]{10,140}\?)", "question"),
)

#: A sentence that sounds like an action but names no owner and no time is a
#: musing, not a commitment. Flagging every "we should probably" is how a
#: meeting record becomes unusable.
WEAK_MARKERS = (
    "should probably", "probably", "might", "maybe", "perhaps", "possibly",
    "może", "chyba", "prawdopodobnie", "ewentualnie", "warto by", "jeśli się uda",
)

#: An `Action item:` line names a task and no owner — by design, because that is
#: how a ticket is written. The first version's pattern required a colon
#: immediately after "action item" and so matched nothing at all.
ACTION_ITEM = re.compile(r"^\s*action items?\s*[:：-]\s*(?P<what>.{4,200})$", re.IGNORECASE)

#: Words that look like names because they start a line with a capital and end
#: with a colon. They are labels; treating them as speakers files the sentence
#: under a person who does not exist and drops the actual speaker.
NOT_A_NAME = {
    "note", "notes", "status", "summary", "decision", "decisions", "action",
    "action item", "todo", "next", "next steps", "agenda", "attendees", "date",
    "topic", "q", "a", "uwaga", "wniosek", "decyzja", "zadanie", "temat",
    "podsumowanie", "pytanie", "odpowiedź",
}

SPEAKER_LINE = re.compile(
    r"^\s*(?:\[(?P<stamp>[\d:.,]+)\]\s*)?"
    r"(?:(?P<who>[A-ZŻŹĆĄŚĘŁÓŃ][\wąćęłńóśźż .'-]{0,40}?)\s*[:：]\s*)?"
    r"(?P<text>.+)$"
)

TIMESTAMP = re.compile(r"^\s*\[?(?P<stamp>\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)\]?\s*")


@dataclass
class Line:
    index: int
    speaker: str
    text: str
    stamp: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"index": self.index, "speaker": self.speaker, "text": self.text, "stamp": self.stamp}


@dataclass
class Item:
    kind: str  # action | decision | question
    text: str
    speaker: str = ""
    stamp: str = ""
    rule: str = ""
    weak: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "text": self.text, "speaker": self.speaker,
                "stamp": self.stamp, "rule": self.rule, "weak": self.weak}

    def sentence(self) -> str:
        where = f" ({self.speaker})" if self.speaker else ""
        when = f" [{self.stamp}]" if self.stamp else ""
        return f"{self.text.strip()}{where}{when}"


@dataclass
class Record:
    title: str = ""
    started: str = ""
    items: List[Item] = field(default_factory=list)
    #: Speaker name → number of turns. Turn count is not airtime, but a meeting
    #: where one person has 80% of the turns is a different meeting than the
    #: transcript suggests, and it is worth being able to see.
    turns: Dict[str, int] = field(default_factory=dict)
    lines: int = 0
    words: int = 0

    def of(self, kind: str) -> List[Item]:
        return [i for i in self.items if i.kind == kind]

    @property
    def actions(self) -> List[Item]:
        return self.of("action")

    @property
    def decisions(self) -> List[Item]:
        return self.of("decision")

    @property
    def questions(self) -> List[Item]:
        return self.of("question")

    def summary(self) -> str:
        if not self.lines:
            return "Pusty zapis — nie ma czego streścić."
        if not self.items:
            return (
                f"{self.lines} linii, {self.words} słów, i żadna z tych reguł nie znalazła decyzji ani "
                f"zadania. To znaczy, że reguły nic nie złapały — nie, że nic nie ustalono."
            )
        parts = []
        if self.decisions:
            parts.append(f"{len(self.decisions)} decyzji")
        if self.actions:
            parts.append(f"{len(self.actions)} zadań")
        if self.questions:
            parts.append(f"{len(self.questions)} pytań otwartych")
        return f"{self.lines} linii, {self.words} słów: " + ", ".join(parts) + "."

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "started": self.started,
            "lines": self.lines,
            "words": self.words,
            "summary": self.summary(),
            "turns": dict(self.turns),
            "actions": [i.to_dict() for i in self.actions],
            "decisions": [i.to_dict() for i in self.decisions],
            "questions": [i.to_dict() for i in self.questions if not i.weak],
        }

    def as_text(self) -> str:
        """A meeting record somebody can paste into a ticket."""
        out: List[str] = []
        if self.title:
            out.append(self.title)
        if self.started:
            out.append(self.started)
        out.append("")
        if self.decisions:
            out.append("Decyzje:")
            for item in self.decisions:
                out.append(f"  • {item.sentence()}")
            out.append("")
        if self.actions:
            out.append("Do zrobienia:")
            for item in self.actions:
                out.append(f"  • {item.sentence()}")
            out.append("")
        if self.questions:
            out.append("Otwarte pytania:")
            for item in self.questions:
                if not item.weak:
                    out.append(f"  • {item.sentence()}")
            out.append("")
        if self.turns:
            top = sorted(self.turns.items(), key=lambda kv: -kv[1])
            total = sum(self.turns.values()) or 1
            share = ", ".join(f"{name} {count / total:.0%}" for name, count in top[:5])
            out.append(f"Uczestnicy: {share}")
        return "\n".join(out).strip()


# ── reading ───────────────────────────────────────────────────────────
def read_transcript(text: str, *, title: str = "", started: str = "") -> List[Line]:
    """Split a transcript into speaker turns, keeping what little structure there is.

    Handles the three formats that actually get pasted: ``Speaker: text``,
    ``[00:12] Speaker: text``, and plain paragraphs. A line without a colon is
    attributed to whoever spoke last, because that is what a wrapped sentence
    looks like after copy-paste.
    """
    lines: List[Line] = []
    last_speaker = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        stamp = ""
        match = TIMESTAMP.match(stripped)
        if match:
            stamp = match.group("stamp")
            stripped = stripped[match.end():]
        speaker = last_speaker
        body = stripped
        header = re.match(r"^([A-ZŻŹĆĄŚĘŁÓŃ][\wąćęłńóśźż .'-]{0,40}?)\s*[:：]\s*(.*)$", stripped)
        if header and len(header.group(1).split()) <= 4:
            candidate = header.group(1).strip()
            if candidate.lower() not in NOT_A_NAME:
                speaker = candidate
                body = header.group(2).strip()
                last_speaker = speaker
        if not body:
            continue
        lines.append(Line(index=len(lines), speaker=speaker, text=body, stamp=stamp))
    return lines


def _capture(pattern: str, text: str) -> Optional[Tuple[str, str]]:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return None
    groups = match.groupdict()
    what = (groups.get("what") or groups.get("who") or match.group(0)).strip(" ,.;:")
    if len(what) < 3:
        return None
    return what, match.group(0).strip()


def _is_weak(text: str) -> bool:
    """Whether the whole line, not just the captured fragment, hedges.

    ``I'll probably send it`` captures ``probably send it`` — the hedge is inside
    the capture here, but ``I might send it by Friday`` captures ``send it by
    Friday`` and the hedge is outside it. Both have to count, so the caller
    passes the full line.
    """
    lowered = text.lower()
    return any(marker in lowered for marker in WEAK_MARKERS)


def extract(lines: Sequence[Line]) -> List[Item]:
    """Every candidate, with the rule that found it and whether it is weak."""
    items: List[Item] = []
    for line in lines:
        explicit = ACTION_ITEM.match(line.text)
        if explicit:
            items.append(Item(
                kind="action",
                text=explicit.group("what").strip(),
                speaker=line.speaker,
                stamp=line.stamp,
                rule="explicit action item",
                weak=False,
            ))
        for table, kind in ((DECISION_PATTERNS, "decision"),
                            (ACTION_PATTERNS, "action"),
                            (QUESTION_PATTERNS, "question")):
            for pattern, label in table:
                hit = _capture(pattern, line.text)
                if hit:
                    what, _matched = hit
                    items.append(Item(
                        kind=kind,
                        text=what,
                        speaker=line.speaker,
                        stamp=line.stamp,
                        rule=label,
                        weak=_is_weak(line.text),  # the line, never the fragment
                    ))
                    break
    return items


def record(text: str, *, title: str = "", started: str = "") -> Record:
    """The whole job: transcript in, record out."""
    lines = read_transcript(text, title=title, started=started)
    turns: Dict[str, int] = {}
    for line in lines:
        if line.speaker:
            turns[line.speaker] = turns.get(line.speaker, 0) + 1
    items = extract(lines)
    # Deduplicate: the same sentence can match two rules, and a record that says
    # the same decision twice reads as two decisions.
    seen = set()
    unique: List[Item] = []
    for item in items:
        key = (item.kind, item.text.lower()[:60])
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return Record(
        title=title,
        started=started or time.strftime("%Y-%m-%d %H:%M"),
        items=unique,
        turns=turns,
        lines=len(lines),
        words=sum(len(line.text.split()) for line in lines),
    )


def from_file(path: Any, *, title: str = "") -> Record:
    """Read a saved transcript. Plain text only — audio belongs to ``voice``."""
    from pathlib import Path

    target = Path(path)
    text = target.read_text(encoding="utf-8", errors="replace")
    return record(text, title=title or target.stem)


def _turn_advice(rec: Record) -> List[str]:
    """Whether one voice carried the meeting, said as an observation."""
    if not rec.turns:
        return []
    total = sum(rec.turns.values())
    top_name, top_count = max(rec.turns.items(), key=lambda kv: kv[1])
    if total >= 8 and top_count / total > 0.7:
        return [
            f"{top_name} ma {top_count / total:.0%} wypowiedzi. Warto sprawdzić, czy reszta się zgadza, "
            f"a nie tylko milczy."
        ]
    return []


def advise(rec: Record) -> List[str]:
    """What to check before sending the record anywhere."""
    steps: List[str] = []
    if not rec.items:
        steps.append(
            "Nic nie znaleziono. Przejrzyj zapis ręcznie, zanim uznasz, że spotkanie nie miało ustaleń — "
            "te reguły szukają konkretnych zwrotów, nie sensu."
        )
        # Not a `return`: how the room was divided is a separate fact from what
        # was decided, and a meeting with no findings is exactly where "one
        # person did all the talking" is worth knowing.
        steps.extend(_turn_advice(rec))
        return steps
    weak = [i for i in rec.items if i.weak]
    if weak:
        steps.append(
            f"{len(weak)} kandydat(ów) brzmi jak zobowiązanie, ale zawiera 'może'/'chyba'/'should'. "
            f"To jeszcze nie zadanie — zapytaj, zanim wpiszesz je do ticketu."
        )
    unowned = [i for i in rec.actions if not i.speaker]
    if unowned:
        steps.append(f"{len(unowned)} zadań nie ma przypisanej osoby — to zwykle znaczy, że nikt ich nie zrobi.")
    steps.extend(_turn_advice(rec))
    if not steps:
        steps.append("Rekord wygląda spójnie. Przeczytaj go jednak przed wysłaniem — to wyciąg z reguł, nie protokół.")
    return steps
