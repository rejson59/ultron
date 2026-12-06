"""Find the secrets that are about to be committed, before they are.

Brahma's ``security-auditor`` skill is a 26-line markdown file that *tells a
model* to look for hardcoded keys. This module does the looking. That difference
matters: a prompt can be talked out of a finding, and it cannot be run in CI, and
it costs money every time it runs. A scanner is deterministic, free, runs on
every commit, and produces the same answer twice.

What it scans, and why each one:

* **Keyword-shaped assignments** — ``api_key = "…"`` is a secret in 99% of the
  cases where the value is long enough to be one, and a placeholder in the rest.
  The length and alphabet checks are what separate the two.
* **Known provider prefixes** — ``sk-``, ``ghp_``, ``AKIA``, ``AIza``. These are
  unambiguous; a match is a finding, not a maybe.
* **High-entropy strings** — the catch-all for a key with no telltale prefix.
  Noisy by nature, so it only fires on strings that look like keys and only
  when the surrounding line names one.
* **Private keys** — ``-----BEGIN … PRIVATE KEY-----`` is never a false positive.

What it deliberately does not do: talk to a network, read outside the folder it
was given, or "fix" anything. A scanner that edits is a scanner whose findings
cannot be trusted the second time.

The output separates *confirmed* from *suspected*, because a report that cries
wolf on every ``password = os.environ[...]`` gets ignored on the day it is right.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: Extensions worth reading. A .png cannot hold a secret in a way this finds,
#: and walking every binary in a venv makes the scan slow enough not to run.
TEXT_SUFFIXES = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".conf", ".env", ".txt", ".md", ".sh", ".ps1", ".bat",
    ".java", ".go", ".rs", ".rb", ".php", ".sql", ".xml", ".properties",
    ".kt", ".swift", ".c", ".h", ".cpp", ".cs", ".gradle", ".lock",
}

#: Never walked. These are dependencies, not the user's code, and a finding
#: inside site-packages is not actionable by the person who ran the scan.
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist",
    "build", ".mypy_cache", ".pytest_cache", ".ruff_cache", "site-packages",
    ".tox", "target", "vendor", ".next", ".nuxt", "coverage", ".idea", ".vscode",
}

#: Unambiguous credential shapes. A hit here is high confidence on its own.
KNOWN_PREFIXES: List[Tuple[str, str, str]] = [
    (r"\bsk-[A-Za-z0-9]{20,}\b", "OpenAI-style key", "critical"),
    (r"\bsk-ant-[A-Za-z0-9\-_]{20,}\b", "Anthropic key", "critical"),
    (r"\bghp_[A-Za-z0-9]{30,}\b", "GitHub personal access token", "critical"),
    (r"\bgithub_pat_[A-Za-z0-9_]{30,}\b", "GitHub fine-grained token", "critical"),
    (r"\bAKIA[0-9A-Z]{16}\b", "AWS access key id", "critical"),
    (r"\bAIza[0-9A-Za-z\-_]{35}\b", "Google API key", "critical"),
    (r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b", "Slack token", "critical"),
    (r"\bglpat-[0-9A-Za-z\-_]{20,}\b", "GitLab token", "critical"),
    (r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b", "JWT", "warning"),
    (r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----", "private key block", "critical"),
]

#: Names that mean "this value is a credential". Used both to find an
#: assignment and to decide whether a high-entropy string is interesting.
SECRET_NAMES = (
    "api_key", "apikey", "api-key", "secret", "secret_key", "token", "password",
    "passwd", "pwd", "access_key", "private_key", "client_secret", "auth_token",
    "bearer", "credential", "session_key", "signing_key",
)

_ASSIGNMENT = re.compile(
    r"""(?P<name>[A-Za-z_][A-Za-z0-9_\-]{2,40})\s*(?P<op>[:=])\s*
        (?P<quote>["'`])(?P<value>[^"'`\n]{8,200})(?P=quote)""",
    re.VERBOSE,
)

#: Values that are obviously not secrets, whatever they are called.
PLACEHOLDERS = (
    "your_", "your-", "xxx", "<", ">", "changeme", "change_me", "example",
    "placeholder", "todo", "fixme", "dummy", "sample", "fake", "test_key",
    "none", "null", "true", "false", "redacted", "***", "...",
)

_ENV_REFERENCE = re.compile(r"""(?:os\.environ|os\.getenv|getenv|process\.env|env\[|\$\{|\$[A-Z_])""")

#: `name = get("ENV_VAR", "default")` — the second argument is a fallback, not
#: the credential. Detected by shape so it works for any wrapper, not just the
#: one this project happens to use.
_READER_CALL = re.compile(r"""["']?\s*(?:get|config|setting|reader|load|fetch|lookup)\(\s*["']""")

#: The line is fine if the value is assembled at runtime, not written down.
_SAFE_EXPRESSION = re.compile(r"""^\s*(?:f["']|["'][^"']*["']\s*[+%]|[A-Za-z_][A-Za-z0-9_.]*\()""")

#: A line that defines a matcher — `re.compile(...)`, a rule tuple, a pattern
#: assignment — is describing credentials, not holding one. Without this, a
#: scanner flags its own rule table, and so does every project that ships one.
_PATTERN_DEFINITION = re.compile(
    # A regex literal in source: a raw string with escapes, character classes,
    # alternatives with `|` inside a quoted run, or a quantifier brace. These
    # are the *descriptions* of credentials this project ships, and a scanner
    # that flags them is a scanner nobody runs twice.
    r"""(?:re\.(?:compile|match|search|fullmatch|sub)\s*\(|r["'][^"']*\\[bswdWSD]|\{\d+(?:,\d*)?\})""",
    re.VERBOSE,
)


#: Where fake keys belong. A test that mocks a provider needs a literal that
#: looks like a key; calling that an incident is how a scanner teaches people
#: to ignore it. Reported, separated, and never counted as critical.
#: A path segment, not a substring: "tests/test_api.py" has no "/tests/" after
#: the folder and no "test_" before the file name, and matched neither — which
#: is how a fake token in a test file was reported as a suspected leak.
FIXTURE_DIRS = {"tests", "test", "spec", "specs", "__tests__", "fixtures", "testdata"}


def _is_fixture(path: str, line: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    if any(part.lower() in FIXTURE_DIRS for part in parts[:-1]):
        return True
    name = parts[-1].lower()
    if name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py" or name.startswith("conftest"):
        return True
    lowered = line.lower()
    return any(
        marker in lowered
        for marker in ("dummy", "fake", "not a real", "nieprawdziw", "example key", "sample key", "atrapa")
    )


@dataclass
class Finding:
    """One suspected secret, with enough context to act on it."""

    path: str
    line: int
    kind: str
    severity: str
    #: Only ever a redacted form: a report that prints the secret it found is a
    #: second copy of the leak, in a file more people can read than the first.
    excerpt: str
    confidence: str  # "confirmed" | "suspected" | "fixture"
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "line": self.line,
            "kind": self.kind,
            "severity": self.severity,
            "excerpt": self.excerpt,
            "confidence": self.confidence,
            "reason": self.reason,
        }


@dataclass
class Report:
    root: str
    findings: List[Finding] = field(default_factory=list)
    files_scanned: int = 0
    skipped_files: int = 0
    complete: bool = True
    stop_reason: str = ""

    @property
    def critical(self) -> List[Finding]:
        return [f for f in self.findings if f.severity == "critical"]

    @property
    def confirmed(self) -> List[Finding]:
        return [f for f in self.findings if f.confidence == "confirmed"]

    @property
    def fixtures(self) -> List[Finding]:
        return [f for f in self.findings if f.confidence == "fixture"]

    def summary(self) -> str:
        """One sentence, with the number that decides whether to panic."""
        if not self.findings:
            return f"Nic nie znalazłem w {self.files_scanned} plikach. To nie znaczy „bezpieczne” — znaczy tyle, że te wzorce nic nie złapały."
        parts = [f"{len(self.confirmed)} potwierdzonych", f"{len(self.critical)} krytycznych"]
        if self.fixtures:
            parts.append(f"{len(self.fixtures)} w atrapach testowych (nie są wyciekiem)")
        suspected = len(self.findings) - len(self.confirmed) - len(self.fixtures)
        if suspected:
            parts.append(f"{suspected} podejrzanych")
        if not self.critical:
            return (
                f"{', '.join(parts)} w {self.files_scanned} plikach. "
                "Nic krytycznego: wszystko, co znalazłem, siedzi w testach albo jest zbyt krótkie, by być kluczem. "
                "To nie dowód, że nic nie ma — to wynik tych wzorców."
            )
        return (
            f"{', '.join(parts)} w {self.files_scanned} plikach. "
            f"Najpierw unieważnij klucz, potem usuń go z historii git — usunięcie pliku nie usuwa go z commitów."
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "root": self.root,
            "findings": [f.to_dict() for f in self.findings],
            "critical": len(self.critical),
            "confirmed": len(self.confirmed),
            "fixtures": len(self.fixtures),
            "files_scanned": self.files_scanned,
            "skipped_files": self.skipped_files,
            "complete": self.complete,
            "stop_reason": self.stop_reason,
            "summary": self.summary(),
        }


# ── entropy ───────────────────────────────────────────────────────────
def shannon_entropy(value: str) -> float:
    """Bits of entropy per character, the standard way to spot a random key.

    A prose word scores around 3; a hex key around 4; a base64 key around 5.
    The threshold in this module is deliberately high, because the cost of a
    false positive is that the next real finding is ignored.
    """
    if not value:
        return 0.0
    counts: Dict[str, int] = {}
    for char in value:
        counts[char] = counts.get(char, 0) + 1
    length = len(value)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def _redact(value: str) -> str:
    """Show enough to identify the secret, never enough to use it.

    Four leading characters is what a person needs to find which key it is in a
    provider's console ("the one starting sk-ab…"). Everything after that is
    replaced, because the report travels — into a ticket, a log, a screenshot.
    """
    value = value.strip()
    if len(value) <= 8:
        return "*" * len(value)
    return value[:4] + "…" + "*" * min(8, max(0, len(value) - 4))


def _is_placeholder(value: str) -> bool:
    lowered = value.lower()
    if any(marker in lowered for marker in PLACEHOLDERS):
        return True
    if _ENV_REFERENCE.search(value):
        return True
    if _SAFE_EXPRESSION.search(value):
        return True
    # "abcabcabc", "000000000", "aaaaaaaa" — repeated patterns are not keys.
    if len(set(value)) <= 3:
        return True
    return False


def _looks_like_a_key(value: str) -> bool:
    """Long, varied, and long enough to be a credential rather than a word."""
    if len(value) < 16:
        return False
    if " " in value:
        return False
    # ENV_VAR_NAMES are names, not secrets: all caps, digits and underscores,
    # no lowercase randomness. A list of them is configuration, not a leak.
    if re.fullmatch(r"[A-Z][A-Z0-9_]{3,}", value):
        return False
    # A URL is not a key. It has slashes, dots and a scheme, and it is the most
    # common false positive in a config file; a credential *inside* a URL is a
    # different pattern and is reported by the keyword check instead.
    if re.match(r"^[a-z][a-z0-9+.-]*://", value, re.IGNORECASE):
        return False
    if value.count("/") + value.count(".") > len(value) / 6:
        return False
    return shannon_entropy(value) >= 3.5


def scan_text(text: str, path: str = "<memory>") -> List[Finding]:
    """Every finding in one blob of text. Pure, so it can be tested without a disk."""
    findings: List[Finding] = []
    lines = text.splitlines()
    fixture_file = _is_fixture(path, "")

    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        # A comment that *describes* a key is not a key. Only obvious comment
        # prefixes are skipped: a commented-out assignment is still a leak.
        if stripped.startswith(("// ", "# ", "* ", "/* ", "-- ")):
            # A comment that *describes* a bug ("it looked for token: and found")
            # is prose. A commented-out assignment is still a leak, so only a
            # comment with an assignment in it survives this check.
            if not re.search(r"""[A-Za-z_][A-Za-z0-9_]*\s*=\s*["'][^"'\s]{8,}["']""", stripped):
                continue

        defining_pattern = bool(_PATTERN_DEFINITION.search(line))

        for pattern, kind, severity in KNOWN_PREFIXES:
            match = re.search(pattern, line)
            if match:
                findings.append(
                    Finding(
                        path=path,
                        line=number,
                        kind=kind,
                        severity="warning" if fixture_file else severity,
                        excerpt=_redact(match.group(0)),
                        confidence="fixture" if fixture_file else "confirmed",
                        reason=(
                            "inside a test fixture: a fake key that looks like a real one is the point of the test"
                            if fixture_file
                            else "the shape belongs to one provider and is not used for anything else"
                        ),
                    )
                )

        if defining_pattern:
            # Everything below reads a *literal*, and this line's literals are
            # regex source. Skip the rest of the checks for it.
            continue

        assignment = _ASSIGNMENT.search(line)
        # `get("VAR", "default")` puts the call before the captured group; the
        # window has to include it, or the rule never fires.
        reads_from_a_reader = bool(_READER_CALL.search(line[max(0, assignment.start() - 40):] if assignment else ""))
        if assignment and not reads_from_a_reader:
            name = assignment.group("name")
            value = assignment.group("value")
            lowered_name = name.lower().replace("-", "_")
            if any(secret in lowered_name for secret in SECRET_NAMES) and not _is_placeholder(value):
                # The name is already half the evidence: a literal value under
                # `api_key` is a key whether or not it looks random. Requiring
                # high entropy here missed a real one ("Zx9" repeated twelve
                # times is weak, but it is still a credential written down) —
                # entropy now only decides confirmed vs suspected.
                entropy = shannon_entropy(value)
                fixture = fixture_file or _is_fixture(path, line)
                if len(value) >= 16 or _looks_like_a_key(value):
                    findings.append(
                        Finding(
                            path=path,
                            line=number,
                            kind=f"hardcoded {name}",
                            severity="warning" if fixture else "critical",
                            excerpt=_redact(value),
                            confidence="fixture" if fixture else ("confirmed" if len(value) >= 20 and entropy >= 3.0 else "suspected"),
                            reason="a credential-shaped name with a literal, non-placeholder value",
                        )
                    )
                elif len(value) >= 8:
                    findings.append(
                        Finding(
                            path=path,
                            line=number,
                            kind=f"hardcoded {name}",
                            severity="warning",
                            excerpt=_redact(value),
                            confidence="fixture" if fixture_file else "suspected",
                            reason="a credential-shaped name with a short literal value — probably a fixture, possibly a real but weak secret",
                        )
                    )

        # The catch-all, only on lines that already talk about a credential:
        # an untargeted entropy scan on a whole file flags every hash constant.
        if not assignment and any(secret in line.lower() for secret in SECRET_NAMES):
            for quoted in re.findall(r"""["'`]([^"'`\s]{24,200})["'`]""", line):
                if _looks_like_a_key(quoted) and not _is_placeholder(quoted):
                    in_fixture = fixture_file or _is_fixture(path, line)
                    findings.append(
                        Finding(
                            path=path,
                            line=number,
                            kind="high-entropy string near a credential name",
                            severity="warning",
                            excerpt=_redact(quoted),
                            confidence="fixture" if in_fixture else "suspected",
                            reason="long, random-looking, and on a line that mentions a credential",
                        )
                    )
                    break

    return findings


def _iter_files(root: Path, *, max_bytes: int) -> Iterable[Path]:
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = Path(current) / name
            if path.suffix.lower() not in TEXT_SUFFIXES and name not in (".env", ".env.local"):
                continue
            try:
                if path.stat().st_size > max_bytes:
                    continue
            except OSError:
                continue
            yield path


def scan(
    root: Optional[str] = None,
    *,
    max_files: int = 4000,
    max_bytes: int = 512 * 1024,
) -> Report:
    """Walk a folder and report what looks like a credential.

    Read-only, offline, and bounded: a scan that can be pointed at ``/`` and
    take an hour is a scan nobody runs before a commit.
    """
    root_path = Path(root or ".").expanduser().resolve()
    report = Report(root=str(root_path))
    if not root_path.is_dir():
        report.complete = False
        report.stop_reason = "to nie jest katalog"
        return report

    for path in _iter_files(root_path, max_bytes=max_bytes):
        if report.files_scanned >= max_files:
            report.complete = False
            report.stop_reason = f"zatrzymane na {max_files} plikach"
            break
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            report.skipped_files += 1
            continue
        report.files_scanned += 1
        try:
            relative = str(path.relative_to(root_path))
        except ValueError:
            relative = str(path)
        report.findings.extend(scan_text(text, path=relative))

    # Critical first, then by file, so the top of the list is the thing to fix.
    report.findings.sort(key=lambda f: (f.severity != "critical", f.path, f.line))
    return report


def advise(report: Report) -> List[str]:
    """What to do about it, in the order that limits the damage."""
    if not report.findings:
        return ["Brak trafień to brak trafień tych wzorców. Klucz trzymany w złym miejscu i tak trzeba obrócić."]
    steps = [
        "1. Unieważnij klucz u dostawcy. Zanim usuniesz plik: usunięcie z repo nie usuwa go z historii ani z kopii, które ktoś już pobrał.",
        "2. Obróć na nowy i wstaw go przez zmienną środowiskową albo plik .env, który jest w .gitignore.",
    ]
    if report.confirmed:
        steps.append(
            f"3. {len(report.confirmed)} trafień jest potwierdzonych kształtem — to nie styl, to format konkretnego dostawcy."
        )
    steps.append(
        "4. Dopiero potem przepisz historię (git filter-repo) — przepisanie historii zmienia wszystkie hashe commitów i wymaga uzgodnienia z każdym, kto ma kopię."
    )
    return steps
