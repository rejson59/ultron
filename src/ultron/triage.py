"""Turn a test run into a diagnosis, not a wall of red.

Everyone who has run pytest has had the same two experiences: a suite of 800
tests where the useful sentence is on line 3,714, and a suite where the same
test fails for a reason that is not about the test at all — a missing environment
variable, a fixture pointing at a path from somebody else's laptop, a network
call in a test that was supposed to be offline.

``ultron.triage`` reads what pytest prints and answers three questions:

* **What failed**, grouped by cause rather than by file. Forty tests failing
  because one fixture is broken is one problem, and a report that lists forty
  makes it look like forty.
* **Why** — classified from the traceback and the message, into a small set of
  causes that imply different fixes. This is a rule table, not a model: it is
  wrong out loud rather than wrong politely, and the same input always gives the
  same answer.
* **Is it flaky** — a test that passes on a rerun was a random-order or
  timing problem, and calling that "fixed" is how a suite becomes untrustworthy.

It never rewrites the test. The output is a diagnosis with a next step, because
the one thing a failing build needs is somebody who knows what to do.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

#: A cause, and what to do about it. The order matters: the first pattern that
#: matches a failure's text wins, and the more specific ones come first because
#: an assertion failure inside a network test is still a network test.
CAUSES: Sequence[Tuple[str, str, str]] = (
    (
        "network",
        r"ConnectionError|ConnectionRefused|NameResolutionError|MaxRetryError|"
        r"Temporary failure in name resolution|urlopen error|SSLError|"
        r"socket\.gaierror|requests\.exceptions|httpx\.ConnectError",
        "test dotyka sieci. Albo daj mu atrapę transportu, albo oznacz `@pytest.mark.network` "
        "i trzymaj poza domyślnym przebiegiem — test, który zależy od internetu, nie jest testem, "
        "który coś dowodzi.",
    ),
    (
        "missing-permission",
        r"PermissionDenied|needs the permission|wymaga uprawnienia|not granted",
        "brak przyznanego uprawnienia. W teście: `permissions.store().grant(...)` w fixture. "
        "W aplikacji: to jest poprawne zachowanie — pytanie brzmi, czy ekran zgody to pokazuje.",
    ),
    (
        "fixture-path",
        r"FileNotFoundError|No such file or directory|does not exist|nie istnieje",
        "test sięga po ścieżkę, której nie ma. Prawie zawsze to ścieżka bezwzględna albo "
        "założenie o katalogu roboczym — użyj `tmp_path`, nie `Path(__file__).parent`.",
    ),
    (
        "import",
        r"ModuleNotFoundError|ImportError|cannot import name",
        "import się nie zgadza: albo zależność nie jest zainstalowana, albo test importuje "
        "coś, czego już nie ma. `pip install -e \".[dev]\"` i sprawdź nazwę po obu stronach.",
    ),
    (
        "timeout",
        r"timeout|Timeout|timed out|DeadlineExceeded",
        "coś trwało za długo. W teście to zwykle czekanie na wątek, który nigdy nie kończy — "
        "znajdź `join()` bez limitu albo pętlę `while`, która nie ma wyjścia.",
    ),
    (
        "gui",
        r"Qt|QApplication|could not connect to display|qt\.qpa|libGL",
        "test potrzebuje ekranu. W CI ustaw `QT_QPA_PLATFORM=offscreen` i pomiń, gdy brak "
        "bibliotek — test GUI, który wywala cały przebieg, kosztuje więcej niż sprawdza.",
    ),
    (
        "assertion",
        r"AssertionError|assert ",
        "asercja nie przeszła. Przeczytaj dwie wartości w komunikacie, zanim ruszysz test: "
        "jedna z nich zwykle jest poprawna, a druga nie, i to mówi, gdzie jest błąd.",
    ),
    (
        "exception",
        r"Error|Exception|Traceback",
        "kod podniósł wyjątek, którego test nie oczekiwał. To zwykle błąd w kodzie, "
        "nie w teście — sprawdź najpierw, czy ścieżka jest w ogóle pokryta.",
    ),
)

#: pytest's own status letters, in the order they are worth looking at.
FAILING_OUTCOMES = {"F": "failed", "E": "error", "x": "xfailed-unexpectedly"}


@dataclass
class Failure:
    test: str
    cause: str
    remedy: str
    #: The one line from the traceback that says the most — the exception, not
    #: the frame. Frames are the path taken; the exception is where it ended.
    detail: str = ""
    duration: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "test": self.test,
            "cause": self.cause,
            "remedy": self.remedy,
            "detail": self.detail,
            "duration": self.duration,
        }


@dataclass
class Triage:
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    failures: List[Failure] = field(default_factory=list)
    #: Tests that passed on a rerun and failed the first time. A separate list,
    #: because a flaky test is not a passing test.
    flaky: List[str] = field(default_factory=list)
    exit_code: int = 0
    raw_tail: List[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.passed + self.failed + self.errors + self.skipped

    def by_cause(self) -> Dict[str, List[Failure]]:
        grouped: Dict[str, List[Failure]] = defaultdict(list)
        for failure in self.failures:
            grouped[failure.cause].append(failure)
        return dict(grouped)

    def summary(self) -> str:
        if not self.total:
            return "Pusty przebieg: pytest nie wykonał ani jednego testu. Sprawdź ścieżkę i konfigurację."
        if not self.failures:
            return f"{self.passed} przeszło, {self.skipped} pominiętych. Nic nie padło."
        causes = self.by_cause()
        lead = max(causes.items(), key=lambda kv: len(kv[1]))
        broken = self.failed + self.errors
        verb = "padł" if broken == 1 else "padło"
        group = len(lead[1])
        return (
            f"{broken} {verb} z {self.total}. "
            f"Największa grupa: {lead[0]} ({group}) — to zwykle "
            f"{'jeden problem' if group > 1 else 'jeden test'}, nie {group}."
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "failed": self.failed,
            "errors": self.errors,
            "skipped": self.skipped,
            "total": self.total,
            "summary": self.summary(),
            "flaky": self.flaky,
            "exit_code": self.exit_code,
            "causes": {
                cause: [f.to_dict() for f in failures]
                for cause, failures in self.by_cause().items()
            },
        }


def classify(text: str) -> Tuple[str, str]:
    """The cause of a failing test, from its traceback and message.

    First match wins, and the table is ordered specific-to-general. A test that
    fails inside a refused socket connection is a network test even if the last
    line is an AssertionError — the assertion is the symptom, the socket is the
    cause, and fixing the assertion would hide it.
    """
    for name, pattern, remedy in CAUSES:
        if re.search(pattern, text):
            return name, remedy
    return "unknown", "Nie rozpoznaję wzorca. Przeczytaj ostatnią linię tracebacku — tam jest odpowiedź."


def _last_meaningful_line(block: Sequence[str]) -> str:
    """The exception line from a failure block, not the last line of source."""
    found = ""
    for line in block:
        stripped = line.rstrip()
        if not stripped:
            continue
        # Prefer an actual exception line (`E   ValueError: ...`) over pytest's
        # `path:line: ExceptionName` trailer, which names the type but drops the
        # message — and the message is where the reason is.
        if stripped.startswith("E "):
            return stripped[2:].strip()[:200]
        if "Error" in stripped or "Exception" in stripped:
            found = stripped.strip()[:200]
    return found


def parse(output: str, exit_code: int = 1) -> Triage:
    """Read pytest's output — the summary line and the failure blocks.

    Deliberately regex-based rather than plugin-based: this has to work on
    output pasted from a colleague's terminal as well as output from a run we
    started ourselves.
    """
    triage = Triage(exit_code=exit_code)

    # Two shapes to read: the loud banner (`===== 3 failed, 27 passed =====`)
    # and the quiet progress line pytest prints with `-q`
    # (`...F....  [ 90%]` followed by `1 failed, 40 passed in 0.8s`). Only the
    # banner was handled at first, so every `-q` run — which is every CI run —
    # parsed as an empty suite.
    for line in output.splitlines():
        banner = line.startswith("=") and " in " in line
        quiet = " in " in line and bool(re.search(r"\d+ (passed|failed|error|skipped)", line))
        if not (banner or quiet):
            continue
        for count, word in re.findall(r"(\d+) (passed|failed|error|errors|skipped|deselected)", line):
            number = int(count)
            if word == "passed":
                triage.passed = number
            elif word == "failed":
                triage.failed = number
            elif word in {"error", "errors"}:
                triage.errors = number
            elif word == "skipped":
                triage.skipped = number

    # Failure blocks start with a line of underscores around the test id.
    # Stop everything before the short summary: those lines repeat the test ids
    # and the error text, and a regex over the whole output would attribute the
    # first failure's exception to every later one.
    body_only = output.split("=== short test summary info ===", 1)[0]
    blocks = re.split(r"^_{5,} (.+?) _{5,}$", body_only, flags=re.MULTILINE)
    # blocks: [preamble, name1, body1, name2, body2, ...]
    for index in range(1, len(blocks) - 1, 2):
        name = blocks[index].strip()
        body = blocks[index + 1]
        text = name + "\n" + body
        cause, remedy = classify(text)
        triage.failures.append(Failure(test=name, cause=cause, remedy=remedy,
                                       detail=_last_meaningful_line(body.splitlines())))

    # A collection error has a different banner: `ERROR collecting tests/x.py`.
    # Classify from that block only — the same mistake as above, one level up.
    for match in re.finditer(r"^ERROR (?:collecting )?([^\n]+)$", output, re.MULTILINE):
        name = match.group(1).strip()
        if any(f.test == name for f in triage.failures):
            continue
        after = output[match.end():]
        block = after.split("\n____", 1)[0]
        cause, remedy = classify(name + "\n" + block)
        triage.failures.append(Failure(test=name, cause=cause, remedy=remedy,
                                       detail=_last_meaningful_line(block.splitlines())))

    # With `-q -q` (which this project's pyproject sets) pytest prints neither
    # the banner nor a summary line: only `....F... [ 87%]`. Counting the status
    # glyphs is the only way to know how the run went, and it works on output
    # pasted from any terminal, which is the case this module is for.
    if triage.total == 0:
        triage.passed, triage.failed, triage.errors, triage.skipped = _count_progress(output)

    # `--collect-only -q` prints one `tests/test_x.py::test_name` per line and no
    # counts whatsoever. Those tests were discovered but not run, so they are
    # neither passed nor skipped — count them so "0 tests" cannot be mistaken
    # for "the path was wrong".
    if triage.total == 0:
        collected = re.findall(r"^\S+::\S+", output, re.MULTILINE)
        if not collected:
            # `--collect-only -q` with this project's config prints a per-file
            # tally instead: `tests/test_site.py: 41`.
            collected = [m for m in re.findall(r"^(\S+\.py):\s+(\d+)$", output, re.MULTILINE) for _ in range(int(m[1]))]
        if collected:
            triage.passed = 0
            triage.skipped = len(collected)

    triage.raw_tail = [line for line in output.strip().splitlines()[-12:]]
    return triage


#: pytest's glyphs and what each one means for the count.
GLYPHS = {".": "passed", "F": "failed", "E": "errors", "s": "skipped", "x": "skipped", "X": "skipped"}


def _count_progress(output: str) -> Tuple[int, int, int, int]:
    """Count pass/fail glyphs in pytest's progress lines.

    A progress line is glyphs followed by a percentage in brackets. Only lines
    matching that shape are counted, so tracebacks and source listings — which
    contain every one of these characters — cannot inflate the numbers.
    """
    counts = Counter()
    for line in output.splitlines():
        # `{1,}`, not `{4,}`: a suite of one test prints one glyph, and the
        # narrow pattern silently reported it as an empty run.
        match = re.match(r"^[.FEsxX]{1,}.*?\[\s*\d+%\]$", line.strip())
        if not match:
            continue
        for glyph in re.findall(r"[.FEsxX]", line.split("[")[0]):
            counts[GLYPHS[glyph]] += 1
    return counts["passed"], counts["failed"], counts["errors"], counts["skipped"]


def merge_first_and_second(first: Triage, second: Triage) -> Triage:
    """Mark what failed once and passed later: flaky, not fixed.

    This is the difference between a suite people trust and a suite people
    rerun until green. A test that changes its mind has a bug even when the
    second answer is the convenient one.
    """
    first_names = {f.test for f in first.failures}
    second_names = {f.test for f in second.failures}
    merged = Triage(
        passed=second.passed,
        failed=second.failed,
        errors=second.errors,
        skipped=second.skipped,
        failures=second.failures,
        exit_code=second.exit_code,
        raw_tail=second.raw_tail,
    )
    merged.flaky = sorted(first_names - second_names)
    if merged.flaky and not merged.failures:
        # Everything that failed the first time passed the second. That is not
        # a green run; it is a run with a nondeterminism in it.
        merged.failed = len(merged.flaky)
    return merged


def group_counts(triage: Triage) -> List[Tuple[str, int]]:
    """Causes, most common first — the order a person should fix them in."""
    counts = Counter(f.cause for f in triage.failures)
    return counts.most_common()


def advise(triage: Triage) -> List[str]:
    """A next step per cause, ordered by how many tests it would unblock."""
    steps: List[str] = []
    for cause, count in group_counts(triage):
        remedy = next((r for name, _, r in CAUSES if name == cause), "")
        steps.append(f"{count}× {cause}: {remedy}")
    if triage.flaky:
        steps.append(
            f"{len(triage.flaky)} test(ów) przeszło za drugim razem. Zanim uznasz przebieg za zielony, "
            f"znajdź, co jest niedeterministyczne: kolejność, czas, wspólny plik."
        )
    return steps
