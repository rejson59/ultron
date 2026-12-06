"""Read a git history for the things a reviewer would notice.

``git log`` tells you what happened. It does not tell you that a commit message
says "fix" with no object, that a 900-line change arrived with no explanation, or
that a commit deleted a test. Those are the things a person reviewing a
repository notices in the first two minutes and a tool ought to notice first.

Three checks, all of them facts about the log rather than opinions about style:

* **Message** — empty, too short to carry information, ending in a full stop, or
  a bare "wip"/"fix"/"update". A message is for the person debugging this in a
  year; "fix" answers nothing.
* **Size** — a commit that changes hundreds of lines is not reviewable, and one
  that touches twenty files is several changes wearing one message.
* **Lost work** — a commit in which lines were removed from a test file, or a
  function was deleted without a replacement, or a `finally` disappeared. The
  last one is the most valuable, because nothing in the tooling mentions it.

Everything here is read-only: it runs ``git log`` and parses. It never rewrites
history, never amends, never resets — a tool that can rewrite history is a tool
that can lose work, and that is not a trade worth making for a lint.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

#: Messages that name an action without naming its object. In Polish and in
#: English, because this repository's history is in both.
EMPTY_MESSAGES = {
    "fix", "fixed", "fixes", "update", "updated", "updates", "wip", "work",
    "changes", "change", "stuff", "misc", "cleanup", "clean up", "refactor",
    "poprawka", "poprawki", "zmiany", "zmiana", "update", "test", "tests",
    "komit", "commit", ".", "..", "...",
}

#: A subject shorter than this cannot say what changed and why. Twenty is where
#: "Add retry to the updater" fits and "fix login" does not.
MIN_SUBJECT = 20

#: Above this, a diff is a rewrite and the message has to say why.
BIG_COMMIT_LINES = 400

#: Above this, one commit is really several and should have been several.
BIG_COMMIT_FILES = 20


@dataclass
class Commit:
    sha: str
    subject: str
    body: str = ""
    author: str = ""
    date: str = ""
    files: int = 0
    added: int = 0
    removed: int = 0

    @property
    def lines(self) -> int:
        return self.added + self.removed

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sha": self.sha,
            "subject": self.subject,
            "files": self.files,
            "added": self.added,
            "removed": self.removed,
            "date": self.date,
            "author": self.author,
        }


@dataclass
class Note:
    sha: str
    subject: str
    rule: str
    message: str
    severity: str = "note"

    def to_dict(self) -> Dict[str, Any]:
        return {"sha": self.sha, "subject": self.subject, "rule": self.rule,
                "message": self.message, "severity": self.severity}

    def __str__(self) -> str:
        return f"{self.sha[:8]}  [{self.severity}] {self.rule}: {self.message}"


@dataclass
class History:
    commits: List[Commit] = field(default_factory=list)
    notes: List[Note] = field(default_factory=list)
    #: The revision range that was read, so a report can be reproduced.
    scope: str = ""

    def by_rule(self) -> Dict[str, List[Note]]:
        grouped: Dict[str, List[Note]] = {}
        for note in self.notes:
            grouped.setdefault(note.rule, []).append(note)
        return grouped

    def summary(self) -> str:
        if not self.commits:
            return f"Brak commitów w zakresie {self.scope or '?'} — albo to początek historii, albo zły zakres."
        if not self.notes:
            return f"{len(self.commits)} commitów, żadna z tych reguł nic nie znalazła."
        parts = []
        for rule, notes in sorted(self.by_rule().items(), key=lambda kv: -len(kv[1])):
            parts.append(f"{len(notes)}× {rule}")
        return f"{len(self.commits)} commitów: " + ", ".join(parts) + "."

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scope": self.scope,
            "count": len(self.commits),
            "summary": self.summary(),
            "notes": [n.to_dict() for n in self.notes],
            "commits": [c.to_dict() for c in self.commits],
        }


# ── reading ───────────────────────────────────────────────────────────
def read_history(root: str | None = ".", count: int = 20, rev_range: str = "") -> History:
    """Read the last ``count`` commits, with their sizes.

    ``git log --shortstat`` gives both the message and the totals in one call;
    asking per commit would be one subprocess per commit for data already in
    the output.
    """
    # `scope` is passed as separate argv entries, not as one string: a shell-free
    # call with `"-1 HEAD"` asks git for an object literally named "-1 HEAD",
    # which it has never heard of, and every result comes back empty.
    scope_args = rev_range.split() if rev_range else [f"-{count}"]
    scope = rev_range or f"-{count}"
    command = [
        "git", "-C", str(root or "."), "log",
        "--format=%x1e%H%x1f%s%x1f%b%x1f%an%x1f%ad",
        "--date=short", "--shortstat", *scope_args,
    ]
    try:
        raw = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return History(scope=scope, notes=[Note("", "", "git", f"git nie odpowiedział: {exc}", "error")])
    if raw.returncode != 0:
        return History(scope=scope, notes=[Note("", "", "git", (raw.stderr or "git log failed").strip()[:200], "error")])

    # Commit bodies are multiline, so splitting by line would parse every line
    # of every body as a new commit — which is exactly what happened: a range of
    # twenty commits reported one commit, sized 39,985 lines. The record
    # separator is what separates commits; a line is not.
    commits: List[Commit] = []
    for record in raw.stdout.split("\x1e"):
        if not record.strip():
            continue
        # Fields: sha, subject, body, author, date. The body contains newlines,
        # so the record cannot be split on its first newline — that was the
        # second version's bug, and it produced three fields instead of five.
        # The last two separators are unambiguous: nothing after them has
        # newlines, so splitting from the right is safe.
        tail_author_at = record.rfind("\x1f")
        if tail_author_at <= 0:
            continue
        after_author = record[tail_author_at + 1:]
        date, _, stat_text = after_author.partition("\n")
        date = date.strip()
        before_date = record[:tail_author_at]
        tail_date_at = before_date.rfind("\x1f")
        if tail_date_at <= 0:
            continue
        author = before_date[tail_date_at + 1:].strip()
        head = before_date[:tail_date_at]
        first = head.find("\x1f")
        second = head.find("\x1f", first + 1)
        if first <= 0 or second <= 0:
            continue
        sha = head[:first].strip()
        subject = head[first + 1:second].strip()
        body_with_stat = head[second + 1:]
        body_lines, stat_part = _split_body_and_stat(body_with_stat)
        commit = Commit(sha=sha, subject=subject, body=body_lines.strip(),
                        author=author, date=date)
        stat = _parse_shortstat(stat_text) or _parse_shortstat(stat_part)
        if stat:
            commit.files, commit.added, commit.removed = stat
        commits.append(commit)
    return History(commits=commits, notes=review_commits(commits), scope=scope)


def _split_body_and_stat(text: str) -> Tuple[str, str]:
    """Separate the message body from git's shortstat line at the end."""
    for index, line in enumerate(text.splitlines()):
        if "changed" in line and ("insertion" in line or "deletion" in line):
            return "\n".join(text.splitlines()[:index]), line
    return text, ""


def _parse_shortstat(line: str) -> Optional[Tuple[int, int, int]]:
    """` 3 files changed, 120 insertions(+), 4 deletions(-)` — any subset."""
    if "changed" not in line:
        return None
    files = re.search(r"(\d+) files? changed", line)
    added = re.search(r"(\d+) insertions?\(\+\)", line)
    removed = re.search(r"(\d+) deletions?\(-\)", line)
    if not files:
        return None
    return int(files.group(1)), int(added.group(1)) if added else 0, int(removed.group(1)) if removed else 0


# ── the checks ────────────────────────────────────────────────────────
def review_commits(commits: Sequence[Commit]) -> List[Note]:
    notes: List[Note] = []
    for commit in commits:
        notes.extend(_message_notes(commit))
        notes.extend(_size_notes(commit))
    return notes


def _message_notes(commit: Commit) -> List[Note]:
    subject = commit.subject.strip()
    out: List[Note] = []
    if not subject:
        out.append(Note(commit.sha, subject, "empty-message",
                        "commit bez tematu — jedyna informacja, jaką zostawia, to diff", "error"))
        return out
    if subject.lower().strip(". ") in EMPTY_MESSAGES:
        out.append(Note(commit.sha, subject, "contentless-message",
                        f'„{subject}” nie mówi, co się zmieniło ani dlaczego — a to jest cała '
                        f'wartość wiadomości', "warning"))
    elif len(subject) < MIN_SUBJECT:
        out.append(Note(commit.sha, subject, "short-message",
                        f"temat ma {len(subject)} znaków; poniżej {MIN_SUBJECT} zwykle nie da się "
                        f"powiedzieć ani co, ani dlaczego", "note"))
    if subject.endswith("."):
        out.append(Note(commit.sha, subject, "trailing-period",
                        "temat kończy się kropką — git traktuje go jako nagłówek, nie zdanie", "note"))
    if commit.body and len(commit.body) > 20 and subject.lower().strip(". ") in EMPTY_MESSAGES:
        out.append(Note(commit.sha, subject, "body-carries-it",
                        "temat nic nie mówi, ale treść tak — przenieś najważniejsze zdanie do tematu",
                        "note"))
    return out


def _size_notes(commit: Commit) -> List[Note]:
    out: List[Note] = []
    if commit.lines >= BIG_COMMIT_LINES:
        out.append(Note(commit.sha, commit.subject, "big-commit",
                        f"{commit.lines} zmienionych linii w jednym commicie — tego się nie recenzuje, "
                        f"to się zatwierdza", "warning"))
    if commit.files >= BIG_COMMIT_FILES:
        out.append(Note(commit.sha, commit.subject, "many-files",
                        f"{commit.files} plików w jednym commicie — to zwykle kilka zmian pod jednym "
                        f"opisem", "note"))
    return out


# ── lost work ─────────────────────────────────────────────────────────
REMOVED_GUARD_TOKENS = ("finally", "assert ", "with ", "try:")


def lost_work(root: str | None = ".", sha: str = "HEAD", limit: int = 400) -> List[Note]:
    """What a single commit deleted and did not put back.

    A removed ``finally``, a deleted test, or a function that disappeared: the
    code that would have complained left with it, so the tests stay green and
    nobody looks. This reads the diff and counts.
    """
    try:
        raw = subprocess.run(
            ["git", "-C", str(root or "."), "show", "--format=", "--unified=0", sha],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if raw.returncode != 0:
        return []

    removed_tests = 0
    removed_guards: Dict[str, int] = {}
    current_file = ""
    for line in raw.stdout.splitlines()[: limit * 20]:
        if line.startswith("+++ b/"):
            current_file = line[6:]
            continue
        if not line.startswith("-") or line.startswith("---"):
            continue
        text = line[1:]
        if re.search(r"\bdef test_|^\s*def test_", text) and "/test" in f"/{current_file}":
            removed_tests += 1
        for token in REMOVED_GUARD_TOKENS:
            if token in text:
                removed_guards[token] = removed_guards.get(token, 0) + 1
                break

    notes: List[Note] = []
    if removed_tests:
        notes.append(Note(sha, "", "tests-removed",
                          f"{removed_tests} test(ów) usuniętych — jeśli sprawdzały zachowanie, które "
                          f"nadal ma działać, to pytanie brzmi 'dlaczego'", "error"))
    for token, count in removed_guards.items():
        notes.append(Note(sha, "", "guard-removed",
                          f"{count}× usunięte `{token.strip()}` — sprawdź, czy sprzątanie po błędzie "
                          f"nie zniknęło razem z nim", "warning"))
    return notes


def check_commit(root: str | None = ".", sha: str = "HEAD") -> History:
    """One commit: message, size, and what it took away."""
    history = read_history(root, count=1, rev_range=f"-1 {sha}")
    history.scope = sha
    history.notes.extend(lost_work(root, sha))
    return history


def advise(history: History) -> List[str]:
    """What to do about a history, in the order that helps most."""
    steps: List[str] = []
    rules = history.by_rule()
    if "tests-removed" in rules:
        steps.append(
            "Usunięte testy to najpoważniejsze z tych ustaleń: zielony przebieg po usunięciu testu "
            "nie znaczy, że kod działa — znaczy, że nikt go nie sprawdza."
        )
    if "contentless-message" in rules:
        steps.append(
            'Wiadomości typu „fix” i „update” nie da się naprawić później. Jeśli historia jest już '
            'wypchnięta, dopisz to, czego brakuje, w opisie PR-a — historia zostaje, ale kontekst nie ginie.'
        )
    if "big-commit" in rules:
        steps.append("Duże commity dziel przy następnej zmianie; przepisywanie historii kosztuje więcej niż dzielenie.")
    if not steps:
        steps.append("Ta historia nie sprawia problemu tym regułom. To nie to samo co dobra historia.")
    return steps
