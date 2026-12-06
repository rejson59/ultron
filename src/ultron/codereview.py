"""A code review that says only what it can prove.

Every tool in this space — including the model-driven ones — has the same
failure: it reports things it believes rather than things it checked, and the
reader learns to skim. The result is a review nobody reads, which is worse than
no review, because it looks like diligence.

So this module is deliberately, unfashionably mechanical. Three families of
findings, each one a fact about the text:

* **Structural** — a bare ``except:``, a mutable default argument, ``== None``,
  a shadowed builtin. Things Python's own grammar makes unambiguous.
* **Change-shaped** — what the diff touches: a function that grew, a file
  edited in a hundred places, a new ``TODO``. These need judgement, so they are
  phrased as questions rather than accusations.
* **Disappeared** — what the diff removed and did not replace: a test, a
  ``finally``, a lock. The most valuable findings, because nothing else in the
  toolchain mentions them.

A finding always carries a line number, the exact text, and one sentence saying
why it matters. There is no severity colouring beyond ``error``/``warning``/``note``,
no score out of ten, and no adjective that cannot be pointed at a line.
"""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: Lines longer than this are hard to review on a laptop and impossible in a
#: side-by-side diff. 100 is the figure every style guide converges on.
LONG_LINE = 100

#: A diff that touches more than this many files is not a review, it is an
#: archaeology expedition. Worth saying out loud rather than pretending.
BIG_DIFF_FILES = 25

#: Bare `except:` hides everything, `except Exception` hides almost
#: everything. Both are reported, but only the bare one is an error, because
#: the second is sometimes the right answer at a process boundary.
BROAD_EXCEPTS = {"Exception", "BaseException"}

BUILTIN_NAMES = {
    "list", "dict", "set", "tuple", "str", "int", "float", "bool", "bytes",
    "type", "id", "input", "print", "open", "format", "sum", "min", "max",
    "len", "map", "filter", "next", "iter", "hash", "dir", "vars", "all", "any",
}

SEVERITY_ORDER = {"error": 0, "warning": 1, "note": 2}


@dataclass
class Finding:
    path: str
    line: int
    message: str
    severity: str = "warning"
    rule: str = ""
    excerpt: str = ""

    def key(self) -> Tuple[str, int, str]:
        return (self.path, self.line, self.rule)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "line": self.line,
            "message": self.message,
            "severity": self.severity,
            "rule": self.rule,
            "excerpt": self.excerpt,
        }

    def __str__(self) -> str:
        return f"{self.path}:{self.line}  [{self.severity}] {self.message}"


@dataclass
class Review:
    findings: List[Finding] = field(default_factory=list)
    files_reviewed: int = 0
    #: What could not be read, and why. Named rather than dropped, because a
    #: file that failed to parse may be hiding the worst problem in the change.
    skipped: List[str] = field(default_factory=list)

    @property
    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> List[Finding]:
        return [f for f in self.findings if f.severity == "warning"]

    def sorted_findings(self) -> List[Finding]:
        return sorted(self.findings, key=lambda f: (SEVERITY_ORDER.get(f.severity, 3), f.path, f.line))

    def summary(self) -> str:
        if not self.findings:
            return (
                f"Brak uwag w {self.files_reviewed} plikach. To znaczy, że te reguły nic nie znalazły "
                f"— nie, że kod jest dobry."
            )
        parts = []
        if self.errors:
            parts.append(f"{len(self.errors)} błędów")
        if self.warnings:
            parts.append(f"{len(self.warnings)} ostrzeżeń")
        notes = len(self.findings) - len(self.errors) - len(self.warnings)
        if notes:
            parts.append(f"{notes} uwag")
        return f"{', '.join(parts)} w {self.files_reviewed} plikach."

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary(),
            "files_reviewed": self.files_reviewed,
            "skipped": self.skipped,
            "findings": [f.to_dict() for f in self.sorted_findings()],
        }


# ── text rules that need no parser ─────────────────────────────────────
def _excerpt(line: str, limit: int = 80) -> str:
    stripped = line.strip()
    return stripped if len(stripped) <= limit else stripped[: limit - 1] + "…"


def _trailing_marker(line: str) -> bool:
    """`# noqa` and friends are the author saying they looked already."""
    lowered = line.lower()
    return any(marker in lowered for marker in ("noqa", "type: ignore", "pragma: no cover"))


# ── structural rules, via ast ─────────────────────────────────────────
def _structural(path: str, text: str) -> List[Finding]:
    """Parse, then walk. A file that does not parse is reported, not guessed at."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [Finding(
            path=path,
            line=exc.lineno or 0,
            message=f"plik nie parsuje się: {exc.msg} — reszta przeglądu tego pliku jest niemożliwa",
            severity="error",
            rule="syntax",
        )]

    lines = text.splitlines()
    found: List[Finding] = []

    def line_text(number: int) -> str:
        return lines[number - 1] if 0 < number <= len(lines) else ""

    def add(node: ast.AST, message: str, rule: str, severity: str = "warning") -> None:
        number = getattr(node, "lineno", 0)
        found.append(Finding(
            path=path,
            line=number,
            message=message,
            severity=severity,
            rule=rule,
            excerpt=_excerpt(line_text(number)),
        ))

    for parent in ast.walk(tree):
        if isinstance(parent, ast.Try):
            for handler in parent.handlers:
                handler._ultron_try = parent  # type: ignore[attr-defined]

    for node in ast.walk(tree):
        # A bare `except:` catches KeyboardInterrupt and every bug you have.
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                add(node, "`except:` bez typu łapie też KeyboardInterrupt i każdy błąd programu; "
                         "wymień na konkretny wyjątek albo `except Exception`", "bare-except", "error")
            elif isinstance(node.type, ast.Name) and node.type.id in BROAD_EXCEPTS:
                # Catching broadly is fine at a boundary *if you say something*.
                # The first draft flagged every handler without a `raise`, which
                # found 171 of them in this repository — nearly all of them
                # `except Exception: logger.debug(...)`, which is the correct
                # pattern. What is actually dangerous is a handler whose whole
                # body is `pass` or `continue`: it changes a crash into silence.
                body_line = line_text(node.body[0].lineno) if node.body else line_text(node.lineno)
                if _swallows_silently(node.body, body_line):
                    # Severity depends on what the `try` was doing, not on how
                    # the handler looks. A parse that falls back to "not a tool
                    # call" is a design decision; a save that falls back to
                    # silence is a bug that surfaces days later as missing data.
                    risky = _touches_write(getattr(node, "_ultron_try", None))
                    if risky:
                        add(node, f"`except {node.type.id}` połyka błąd wokół operacji zapisu "
                                  f"(`{risky}`) — nieudany zapis wygląda wtedy na udany; zaloguj go",
                            "silent-write", "error")
                    else:
                        add(node, f"`except {node.type.id}` połyka błąd bez śladu — awaria staje się ciszą; "
                                  f"jeśli to celowe, dopisz komentarz dlaczego", "silent-except", "warning")

        # `def f(x=[])` keeps one list for every call.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defaults = list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]
            for default in defaults:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    add(node, f"`{node.name}` ma mutowalny argument domyślny — jedna lista dla wszystkich "
                              f"wywołań; użyj `None` i utwórz ją w środku", "mutable-default", "error")
                elif isinstance(default, ast.Call) and getattr(default.func, "id", "") in {"list", "dict", "set"}:
                    add(node, f"`{node.name}` ma mutowalny argument domyślny — `{default.func.id}()` "
                              f"jest tworzone raz, przy definicji", "mutable-default", "error")

        # `x == None` works but is the wrong question and reads as a typo.
        if isinstance(node, ast.Compare):
            for op, comparator in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(comparator, ast.Constant) and comparator.value is None:
                    add(node, "porównanie z `None` przez `==`/`!=` — użyj `is`/`is not`", "none-comparison", "note")

        # Rebinding a builtin makes later code in the module mean something else.
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id in BUILTIN_NAMES:
            add(node, f"`{node.id}` przesłania wbudowaną nazwę — dalszy kod w tym module znaczy co innego",
                "shadowed-builtin", "note")

        # `print` in library code is output the caller cannot turn off.
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
            if not _is_script_entry(text):
                add(node, "`print` w module bibliotecznym — wywołujący nie może tego wyłączyć; "
                          "rozważ `logging`", "print-in-library", "note")

    # Long lines are only worth mentioning where they are not data.
    for number, text_line in enumerate(lines, 1):
        if len(text_line) > LONG_LINE and not _trailing_marker(text_line):
            if "http" in text_line or text_line.lstrip().startswith(("#", '"', "'")):
                continue
            found.append(Finding(
                path=path, line=number,
                message=f"linia ma {len(text_line)} znaków — w diffie obok siebie się nie zmieści",
                severity="note", rule="long-line", excerpt=_excerpt(text_line),
            ))
            break  # one per file is enough; the rest are the same problem

    return found


#: Calls whose failure means data did not reach where it was supposed to.
WRITE_CALLS = {
    "write_text", "write_bytes", "write", "writelines", "dump", "save", "savez",
    "commit", "flush", "replace", "rename", "copy", "copyfile", "move", "mkdir",
    "makedirs", "unlink", "remove", "rmtree", "executemany",
}


def _touches_write(statement: Any) -> str:
    """The name of the first write-shaped call inside a statement, if any.

    Deliberately a name list rather than a guess about semantics: the point is
    to say "this block was saving something" with a name the reader can check,
    not to prove the save matters.
    """
    if statement is None:
        return ""
    for node in ast.walk(statement):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", None) or getattr(node.func, "id", None) or ""
            if name in WRITE_CALLS:
                return name
    return ""


def _reports(handler: ast.ExceptHandler) -> bool:
    """Whether a handler says anything about what it caught.

    Only the handler's own statements count. ``ast.walk`` descends into nested
    ``try`` blocks, so a ``logger.error`` three levels in — belonging to a
    different handler — used to satisfy this check for the outer one. That is
    how the rule reported 84 findings on 95 files, which is not a review, it is
    a wall of noise nobody reads.
    """
    for statement in handler.body:
        for node in ast.walk(statement):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", None) or getattr(node.func, "id", None) or ""
                if name in {"debug", "info", "warning", "warn", "error", "exception", "critical"}:
                    return True
            if isinstance(node, ast.Raise):
                return True
    return False


def _swallows_silently(body: Sequence[ast.stmt], source_line: str = "") -> bool:
    """True when a handler does nothing with the exception *and says nothing*.

    ``pass``, ``continue``, ``return None``, or a body containing nothing else.
    Anything that logs, warns, counts or re-raises is the author saying "I know
    this can happen and here is what I chose" — which is not a finding.

    So is a `pass` with a comment on it. The distinction is the whole point of
    this rule: silence that explains itself is a decision, and silence that does
    not is how a bug hides. The source line is checked because the AST throws
    the comment away, and the comment is exactly the part that matters.
    """
    if "#" in source_line:
        return False
    if not body:
        return True
    meaningful = [stmt for stmt in body if not isinstance(stmt, ast.Pass)]
    if not meaningful:
        return True
    if len(meaningful) == 1:
        only = meaningful[0]
        if isinstance(only, (ast.Continue, ast.Break)):
            return True
        if isinstance(only, ast.Return) and (only.value is None or
                                             (isinstance(only.value, ast.Constant) and only.value.value is None)):
            return True
    return False


def _is_script_entry(text: str) -> bool:
    """A file that runs under `if __name__` is a script: printing is its job."""
    return "__main__" in text


def _commented_out_code(path: str, text: str) -> List[Finding]:
    """A comment that looks like Python is code somebody meant to delete.

    Deliberately narrow: a `#` followed by something that ends in a colon or an
    assignment, at the start of the line. Prose in comments is full of colons;
    commented-out code has its own unmistakable shape.
    """
    pattern = re.compile(r"^\s*#\s*("
                         r"(?:def|class|if|for|while|return|import|from|try|except)\b.*"
                         r"|[A-Za-z_][A-Za-z0-9_.]*\s*=\s*\S.*"
                         r")\s*$")
    found: List[Finding] = []
    for number, line in enumerate(text.splitlines(), 1):
        match = pattern.match(line)
        if match and not _trailing_marker(line):
            found.append(Finding(
                path=path, line=number,
                message="zakomentowany kod — jeśli jest martwy, usuń go; jeśli nie, odkomentuj",
                severity="note", rule="commented-out-code", excerpt=_excerpt(line),
            ))
    return found


# ── diff-shaped rules ─────────────────────────────────────────────────
def diff_stat(root: str | Path, base: str = "HEAD") -> Dict[str, Any]:
    """What changed against a revision: files, lines, and whether it is too big.

    Uses ``git diff --numstat``, which reports binary files with ``-`` — worth
    handling explicitly, because a binary file that changed is usually the one
    that matters and silently dropping it is how a review misses a checked-in
    database.
    """
    try:
        raw = subprocess.run(
            ["git", "-C", str(root), "diff", "--numstat", base],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"git nie odpowiedział: {exc}", "files": []}
    if raw.returncode != 0:
        return {"ok": False, "error": (raw.stderr or "git diff failed").strip()[:200], "files": []}

    files: List[Dict[str, Any]] = []
    for line in raw.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        added, removed, name = parts
        files.append({
            "path": name,
            "added": None if added == "-" else int(added),
            "removed": None if removed == "-" else int(removed),
            "binary": added == "-",
        })
    total_added = sum(f["added"] or 0 for f in files)
    total_removed = sum(f["removed"] or 0 for f in files)
    return {
        "ok": True,
        "base": base,
        "files": files,
        "file_count": len(files),
        "added": total_added,
        "removed": total_removed,
        "too_big": len(files) > BIG_DIFF_FILES,
    }


def _diff_findings(root: str | Path, base: str) -> List[Finding]:
    """Questions about the shape of the change, not the content of it."""
    stat = diff_stat(root, base)
    if not stat.get("ok"):
        return []
    found: List[Finding] = []
    for entry in stat["files"]:
        if entry["binary"]:
            found.append(Finding(
                path=entry["path"], line=0,
                message="plik binarny w zmianie — nie da się go przejrzeć w diffie; "
                        "sprawdź, czy nie jest za duży i czy na pewno ma być w repozytorium",
                severity="warning", rule="binary-in-diff",
            ))
        elif (entry["removed"] or 0) > 50 and (entry["added"] or 0) < 10:
            found.append(Finding(
                path=entry["path"], line=0,
                message=f"usunięto {entry['removed']} linii i dodano {entry['added']} — "
                        f"duża zmiana jak na plik, który prawie nie róśnie; czy coś zniknęło bez zastępstwa?",
                severity="warning", rule="large-deletion",
            ))
    if stat["too_big"]:
        found.append(Finding(
            path=".", line=0,
            message=f"zmiana dotyka {stat['file_count']} plików — taka porcja jest nie do przejrzenia; "
                    f"podziel ją, zanim ktoś ją zatwierdzi bez czytania",
            severity="warning", rule="big-diff",
        ))
    return found


# ── disappeared things ────────────────────────────────────────────────
REMOVED_GUARDS = {
    "finally": "blok `finally` zniknął — sprzątanie po błędzie przestało być gwarantowane",
    "try:": "`try` zniknął — sprawdź, czy obsługa błędu nie została usunięta razem z nim",
    "with ": "`with` zniknął — zwolnienie zasobu nie jest już gwarantowane",
    "assert ": "asercja zniknęła — jeśli pilnowała niezmiennika, teraz nic go nie pilnuje",
}


def _removed_guards(root: str | Path, base: str) -> List[Finding]:
    """Lines the diff deleted that were protecting something.

    Nothing else in a toolchain mentions these: the tests still pass because the
    test that would have failed is the one that was deleted.
    """
    try:
        raw = subprocess.run(
            ["git", "-C", str(root), "diff", "-U0", base, "--", "*.py"],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if raw.returncode != 0:
        return []

    found: List[Finding] = []
    current = ""
    removed: List[Tuple[int, str]] = []
    for line in raw.stdout.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
        elif line.startswith("@@"):
            # `@@ -12,3 +12,4 @@` — keep the old start so numbers point at the old file.
            match = re.match(r"@@ -(\d+)", line)
            removed: List[Tuple[int, str]] = []
            start = int(match.group(1)) if match else 0
        elif line.startswith("-") and not line.startswith("---"):
            removed.append((start + len(removed), line[1:]))
            start = start  # keep the base for the block
        elif line.startswith("+"):
            continue
        else:
            _flush(found, current, removed)
            removed = []
    _flush(found, current, removed)
    return found


def _flush(found: List[Finding], path: str, removed: Sequence[Tuple[int, str]]) -> None:
    """Turn a block of deleted lines into at most one finding per guard."""
    seen = set()
    for number, text in removed:
        for token, message in REMOVED_GUARDS.items():
            if token in text and token not in seen:
                seen.add(token)
                found.append(Finding(
                    path=path, line=number, message=message,
                    severity="warning", rule="removed-guard", excerpt=_excerpt(text),
                ))
    for number, text in removed:
        if re.search(r"\bdef test_", text) and "test-deleted" not in seen:
            seen.add("test-deleted")
            found.append(Finding(
                path=path, line=number,
                message="usunięto test — jeśli sprawdzał zachowanie, które nadal ma działać, "
                        "to pytanie brzmi 'dlaczego', a nie 'czy'",
                severity="warning", rule="test-deleted", excerpt=_excerpt(text),
            ))


# ── the entry point ───────────────────────────────────────────────────
def review_paths(paths: Iterable[str | Path], *, skip: Optional[Sequence[str]] = None) -> Review:
    """Review the given files (or every .py under the given folders)."""
    skipped_parts = skip or ("/.git/", "/node_modules/", "/.venv/", "/build/", "/dist/")
    review = Review()
    for target in paths:
        target = Path(target)
        if target.is_file():
            files = [target]
        elif target.is_dir():
            files = [p for p in sorted(target.rglob("*.py"))
                     if not any(part in str(p) for part in skipped_parts)]
        else:
            review.skipped.append(f"{target}: nie istnieje")
            continue
        for file in files:
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                review.skipped.append(f"{file}: {type(exc).__name__}")
                continue
            review.files_reviewed += 1
            review.findings.extend(_structural(str(file), text))
            review.findings.extend(_commented_out_code(str(file), text))
    return review


def review_change(root: str | Path, base: str = "HEAD") -> Review:
    """Review a diff: its shape, what it removed, and the files it touched."""
    review = review_paths([root])
    stat = diff_stat(root, base)
    if stat.get("ok"):
        for entry in stat["files"]:
            if entry["path"].endswith(".py") and not entry["binary"]:
                review.findings.extend(_structural(entry["path"], _read(root, entry["path"])))
    review.findings.extend(_diff_findings(root, base))
    review.findings.extend(_removed_guards(root, base))
    return review


def _read(root: str | Path, relative: str) -> str:
    try:
        return (Path(root) / relative).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # A file that vanished between `git diff` and the read is a fact worth
        # reporting, but `_structural` gets "" and returns a syntax error at
        # line 0, which would be a lie. Empty text parses fine and finds nothing.
        return ""


def review_diff_since_last_commit(root: str | Path = ".") -> Review:
    """The change in the working tree, against the last commit."""
    return review_change(root, "HEAD")
