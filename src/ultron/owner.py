"""Who the assistant is talking to.

Brahma has ``identity.py``: a JSON file with the owner's name, preferred name,
role and location, read at startup. The idea is right and the implementation
is a form: it stores what it is told, and the hard part is not storing it.

The hard part is that a profile invites guessing. Given "name: Ania", a model
will happily decide Ania is female, Polish, a developer, and address her as
all three — and it will be wrong about at least one of them, every time, in a
sentence that sounds confident. A profile that is used badly is worse than no
profile, because the wrongness is personal.

So this module keeps the distinction between **what was said** and **what was
inferred**, and the prompt only ever receives the first:

* Every field records its source: ``stated`` (the user typed it), ``default``
  (it ships with the program), or ``inferred`` (the assistant worked it out).
  Only ``stated`` values reach the prompt. An inferred value is a hypothesis
  for the assistant's own use and is never written down as fact about a person.
* **Empty is a real answer.** A profile with no name produces "the user has
  not said their name", not an invented one and not a blank line the model will
  fill in.
* **Nothing is derived from other fields.** No gender from a name, no language
  from a location. The one place the program needs a language, it asks.
* **Forgetting is a first-class command.** A profile that can only be written
  is a folder of facts about someone with no way to take them back.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .paths import ultron_home

#: The fields worth asking about. Short on purpose: a long profile is a
#: questionnaire, and a questionnaire before the first answer is a bad start.
FIELDS: Dict[str, str] = {
    "name": "what to call them",
    "pronouns": "how they want to be referred to (left blank if they have not said)",
    "language": "the language they would rather be answered in",
    "context": "what they are working on, in their words",
}

STATED = "stated"
DEFAULT = "default"
INFERRED = "inferred"


@dataclass
class Field:
    value: str = ""
    source: str = DEFAULT

    def to_dict(self) -> Dict[str, str]:
        return {"value": self.value, "source": self.source}

    @property
    def usable(self) -> bool:
        """Only what the user actually said may be stated as fact about them."""
        return bool(self.value.strip()) and self.source == STATED


@dataclass
class Owner:
    fields: Dict[str, Field] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for key in FIELDS:
            self.fields.setdefault(key, Field())

    # ── reading ──────────────────────────────────────────────────────────
    def get(self, key: str) -> str:
        """The value if it was stated, otherwise empty — never a guess."""
        f = self.fields.get(key)
        return f.value if f is not None and f.usable else ""

    def known(self) -> Dict[str, str]:
        return {k: self.get(k) for k in self.fields if self.get(k)}

    def is_empty(self) -> bool:
        return not self.known()

    # ── writing ──────────────────────────────────────────────────────────
    def tell(self, key: str, value: str) -> Field:
        """Record something the user said. Always ``stated``."""
        if key not in FIELDS:
            raise KeyError(f"unknown field {key!r}; known: {', '.join(FIELDS)}")
        cleaned = (value or "").strip()
        self.fields[key] = Field(cleaned, STATED if cleaned else DEFAULT)
        return self.fields[key]

    def infer(self, key: str, value: str) -> Field:
        """Record a hypothesis. It will not reach the prompt.

        This exists so that an inference has somewhere to go that is visibly
        not a fact, rather than being quietly promoted to one.
        """
        if key not in FIELDS:
            raise KeyError(f"unknown field {key!r}")
        self.fields[key] = Field((value or "").strip(), INFERRED)
        return self.fields[key]

    def forget(self, key: Optional[str] = None) -> List[str]:
        """Remove one field, or everything. Returns what was removed."""
        if key is None:
            removed = [k for k, f in self.fields.items() if f.value]
            self.fields = {k: Field() for k in FIELDS}
            return removed
        if key not in self.fields:
            raise KeyError(f"unknown field {key!r}")
        had = bool(self.fields[key].value)
        self.fields[key] = Field()
        return [key] if had else []

    # ── the prompt ───────────────────────────────────────────────────────
    def prompt_block(self) -> str:
        """What the model is told about the person, and what it is not.

        The empty case is written out rather than omitted. A missing section
        invites the model to invent one from the conversation; a section that
        says "they have not told you their name" answers the question before
        it is asked.
        """
        known = self.known()
        if not known:
            block = (
                "ABOUT THE PERSON YOU ARE TALKING TO:\n"
                "- They have not told you anything about themselves yet. Do not "
                "guess an age, gender, nationality or profession from their name, "
                "their language or their question, and do not ask for a profile. "
                "Answer the question."
            )
            # A guess that was made and withheld is still worth admitting: the
            # assistant should know its own hypothesis is not a fact, or the
            # next turn will act on it as though it were.
            guessed = sorted(k for k, f in self.fields.items() if f.source == INFERRED and f.value)
            if guessed:
                block += (
                    "\n- You formed a guess about " + ", ".join(guessed) + ". It was not "
                    "confirmed, so it is not written down and you must not act on it "
                    "or mention it."
                )
            return block
        lines = ["ABOUT THE PERSON YOU ARE TALKING TO (all of this, they said themselves):"]
        if known.get("name"):
            lines.append(f"- Call them {known['name']}.")
        if known.get("pronouns"):
            lines.append(f"- Refer to them as {known['pronouns']}.")
        if known.get("language"):
            lines.append(f"- Answer in {known['language']} unless they switch.")
        if known.get("context"):
            lines.append(f"- What they are working on, in their words: {known['context']}")
        missing = [k for k in FIELDS if not known.get(k)]
        if missing:
            lines.append(
                "- Not said, so do not assume: " + ", ".join(missing) + "."
            )
        return "\n".join(lines)

    def describe(self) -> str:
        known = self.known()
        if not known:
            return "owner: nothing known yet — `ultron whoami set name ...`"
        return "owner: " + "; ".join(f"{k}={v}" for k, v in known.items())

    # ── persistence ──────────────────────────────────────────────────────
    def to_dict(self) -> Dict[str, Any]:
        return {"fields": {k: f.to_dict() for k, f in self.fields.items()}}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Owner":
        fields = data.get("fields") or {}
        owner = cls()
        for key, raw in fields.items():
            if key not in FIELDS or not isinstance(raw, dict):
                continue
            owner.fields[key] = Field(str(raw.get("value", "")), str(raw.get("source", DEFAULT)))
        return owner


def path() -> Path:
    return ultron_home() / "owner.json"


def load(where: Optional[Path] = None) -> Owner:
    target = where or path()
    try:
        return Owner.from_dict(json.loads(target.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        # A corrupt profile is not a reason to fail a turn. It is also not a
        # reason to guess: the empty profile says "nothing known", which is
        # true of a file we could not read.
        return Owner()


def save(owner: Owner, where: Optional[Path] = None) -> Path:
    target = where or path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(owner.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)  # atomic: a half-written profile is worse than none
    return target
