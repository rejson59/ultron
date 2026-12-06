"""The secret scanner must find keys and must not cry wolf.

Both halves matter equally. A scanner that misses an AWS key is useless; a
scanner that flags every ``password = os.environ["DB_PASSWORD"]`` is worse than
useless, because the report becomes noise and the real finding is the one that
gets skipped. So the false-positive cases below are as important as the hits.
"""

from __future__ import annotations

import pytest

from ultron import secretscan

# ── real secrets, one of each shape ───────────────────────────────────────
OPENAI_KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
GITHUB_TOKEN = "ghp_" + "a" * 36
AWS_KEY = "AKIA" + "Q" * 16
GOOGLE_KEY = "AIza" + "b" * 35
# Deliberately not a real key, and not a literal run of one character either:
# `Zx9Zx9…` repeats three glyphs, which the scanner correctly reads as a pattern
# rather than a secret. Deterministic, random-looking, revoked before it existed.
FAKE_ASSIGNED = "Fq7Lm2Rt9XvB4KpW8sZy3Nc6Hd1Jg"


def test_an_openai_shaped_key_is_confirmed():
    findings = secretscan.scan_text(f'OPENAI_KEY = "{OPENAI_KEY}"', "app.py")
    assert findings
    assert findings[0].confidence == "confirmed"
    assert findings[0].severity == "critical"
    assert "OpenAI" in findings[0].kind


@pytest.mark.parametrize(
    "line,kind_fragment",
    [
        (f'x = "{GITHUB_TOKEN}"', "GitHub"),
        (f'x = "{AWS_KEY}"', "AWS"),
        (f'x = "{GOOGLE_KEY}"', "Google"),
        ('-----BEGIN RSA PRIVATE KEY-----', "private key"),
    ],
)
def test_known_provider_shapes_are_recognised(line, kind_fragment):
    findings = secretscan.scan_text(line, "f.py")
    assert any(kind_fragment in f.kind for f in findings), findings


def test_a_hardcoded_assignment_is_a_finding():
    findings = secretscan.scan_text(f'api_key = "{FAKE_ASSIGNED}"', "config.py")
    assert findings
    assert "api_key" in findings[0].kind
    assert findings[0].severity == "critical"


def test_the_report_never_prints_the_whole_secret():
    """A report is a second copy of the leak, in a file more people can read."""
    findings = secretscan.scan_text(f'password = "{FAKE_ASSIGNED}"', "x.py")
    assert findings
    excerpt = findings[0].excerpt
    assert FAKE_ASSIGNED not in excerpt, "the excerpt contains the secret in full"
    assert excerpt.startswith(FAKE_ASSIGNED[:4]), "the excerpt must still identify which key it is"
    assert "*" in excerpt


# ── the false positives that decide whether the tool is used ────────────
@pytest.mark.parametrize(
    "line",
    [
        'api_key = os.environ["OPENAI_API_KEY"]',
        'password = os.getenv("DB_PASSWORD")',
        "token = process.env.GITHUB_TOKEN",
        'secret_key = "${SECRET_KEY}"',
        'api_key = "your_api_key_here"',
        'api_key = "<paste your key>"',
        'password = "changeme"',
        'token = ""',
        'api_key = placeholder',
        'PASSWORD = "********"',
        'key = "abcabcabcabcabcabcabcabc"',
    ],
)
def test_configuration_that_reads_from_the_environment_is_not_a_leak(line):
    """These are the correct way to hold a secret, and flagging them teaches
    the user to ignore the tool."""
    findings = secretscan.scan_text(line, "settings.py")
    assert not [f for f in findings if f.severity == "critical"], findings


def test_an_empty_file_finds_nothing():
    assert secretscan.scan_text("", "empty.py") == []


def test_ordinary_code_is_left_alone():
    source = '''
import os
from pathlib import Path

def load():
    return Path.home() / "config.json"

CONSTANT = "a string that is long but obviously not a key"
'''
    assert secretscan.scan_text(source, "module.py") == []


# ── aggregation and advice ──────────────────────────────────────────────
def test_a_scan_walks_a_folder_and_reports_relative_paths(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "conf.py").write_text(f'api_key = "{FAKE_ASSIGNED}"', encoding="utf-8")
    (tmp_path / "clean.py").write_text("print('hello')", encoding="utf-8")

    report = secretscan.scan(str(tmp_path))
    assert report.files_scanned == 2
    assert len(report.findings) == 1
    assert report.findings[0].path.replace("\\", "/") == "sub/conf.py"
    assert report.complete is True


def test_dependencies_are_not_walked(tmp_path):
    """A finding inside node_modules is not actionable and buries the real one."""
    vendored = tmp_path / "node_modules" / "pkg"
    vendored.mkdir(parents=True)
    (vendored / "index.js").write_text(f'const apiKey = "{FAKE_ASSIGNED}"', encoding="utf-8")
    (tmp_path / "app.js").write_text("console.log(1)", encoding="utf-8")

    report = secretscan.scan(str(tmp_path))
    assert report.files_scanned == 1
    assert not report.findings


def test_binary_and_unknown_suffixes_are_skipped(tmp_path):
    (tmp_path / "image.png").write_bytes(b"\x89PNG" + FAKE_ASSIGNED.encode())
    (tmp_path / "notes.py").write_text("x = 1", encoding="utf-8")

    report = secretscan.scan(str(tmp_path))
    assert report.files_scanned == 1, "a PNG cannot hold a secret this tool can find"


def test_the_summary_says_what_to_do_first():
    """Uninstalling the file is the wrong first move; rotating the key is not."""
    report = secretscan.Report(root=".")
    report.findings.append(
        secretscan.Finding(
            path="a.py", line=1, kind="hardcoded api_key", severity="critical",
            excerpt="sk-a…********", confidence="confirmed", reason="literal",
        )
    )
    summary = report.summary()
    assert "potwierdzon" in summary
    steps = " ".join(secretscan.advise(report))
    assert "Unieważnij" in steps
    assert "historii" in steps, "deleting the file is not enough and the advice must say so"


def test_a_clean_scan_says_what_it_did_and_did_not_prove():
    """'No findings' is not 'no secrets', and the sentence must not pretend."""
    report = secretscan.Report(root=".")
    report.files_scanned = 120
    summary = report.summary()
    assert "120" in summary
    assert "nie znaczy" in summary


def test_a_path_that_is_not_a_folder_is_reported_not_crashed():
    report = secretscan.scan("/definitely/not/here/xyz")
    assert report.complete is False
    assert report.stop_reason


def test_the_scan_is_bounded(tmp_path):
    """The cap must be honest: a truncated scan may not present itself as whole."""
    for index in range(5):
        (tmp_path / f"f{index}.py").write_text("x = 1", encoding="utf-8")
    report = secretscan.scan(str(tmp_path), max_files=3)
    assert report.files_scanned == 3
    assert report.complete is False
    assert "3" in report.stop_reason


def test_a_clean_repository_does_not_shout_about_rotating_keys(tmp_path):
    """A summary that says "rotate your key" when nothing is critical is the
    sentence that teaches people to stop reading summaries.

    The file is outside any tests/ folder, so the finding is a real one to the
    scanner — just not a critical one, because the value is too short to be a
    modern key. That is exactly the case the wording has to get right.
    """
    (tmp_path / "a.py").write_text('token = "short-value"', encoding="utf-8")
    report = secretscan.scan(str(tmp_path))
    assert report.critical == []
    assert report.findings, "the scan must still report the short literal"
    summary = report.summary()
    assert "Nic krytycznego" in summary
    assert "unieważnij" not in summary.lower()


def test_a_commented_out_assignment_is_still_a_leak():
    """Comment-skipping must not become an escape hatch: `# api_key = "…"` is
    a key someone meant to remove."""
    value = "Qw3Er5Ty7Ui9Op1As3Df5Gh7Jk9Lz2Xc4Vb6"
    findings = secretscan.scan_text(f'# api_key = "{value}"', "old.py")
    assert findings, "a commented-out literal is a credential that was left behind"


def test_a_comment_that_describes_a_bug_is_prose():
    findings = secretscan.scan_text(
        "    # it because it looked for `token:` and found `\"token\":`. The test below",
        "note.py",
    )
    assert not findings


def test_a_url_is_not_a_key():
    """Config files are full of URLs next to the word api; none of them leak."""
    line = 'base = get("ULTRON_OPENAI_BASE_URL", "https://api.openai.com/v1")'
    assert not secretscan.scan_text(line, "config.py")


def test_the_reader_call_with_a_default_is_not_a_literal():
    """`get("ENV", "default")` is the correct way to hold a secret."""
    assert not secretscan.scan_text('api_key = get("ULTRON_API_KEY", "")', "config.py")
    assert not secretscan.scan_text('token = config.get("TOKEN", "")', "config.py")


def test_environment_variable_names_are_not_values():
    line = 'for key in ("ULTRON_OPENAI_API_KEY", "ULTRON_GEMINI_API_KEY"):'
    assert not secretscan.scan_text(line, "cfg.py")


def test_a_scan_of_a_fixture_folder_reports_fixtures_not_incidents(tmp_path):
    """The repository's own test doubles must not read as live keys."""
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_api.py").write_text('token = "ghp_' + "a" * 36 + '"', encoding="utf-8")

    report = secretscan.scan(str(tmp_path))
    assert report.critical == []
    assert report.fixtures, "a fake token in a test file must be classified as a fixture"
    assert len(report.confirmed) == 0
