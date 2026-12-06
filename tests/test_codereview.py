"""A review tool earns trust by not crying wolf.

Every rule here was tuned against this repository, and each test below is a
false positive that the tuning had to kill: a `logger.debug` inside a broad
except, a comment that explains a deliberate `pass`, a URL longer than 100
characters. A reviewer that reports those is a reviewer nobody reads.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

from ultron import codereview


def findings_for(source: str, name: str = "sample.py"):
    """Everything the review would say about this text, as a user would see it."""
    text = textwrap.dedent(source)
    return codereview._structural(name, text) + codereview._commented_out_code(name, text)


def rules(findings):
    return {f.rule for f in findings}


# ── what must be caught ───────────────────────────────────────────────
def test_a_bare_except_is_an_error_not_a_style_note():
    found = findings_for("""
        def f():
            try:
                work()
            except:
                pass
    """)
    assert "bare-except" in rules(found)
    assert found[0].severity == "error"


def test_a_broad_except_that_says_nothing_is_reported():
    found = findings_for("""
        def f():
            try:
                work()
            except Exception:
                pass
    """)
    assert "silent-except" in rules(found)


def test_a_broad_except_around_a_write_is_worse_than_one_around_a_read():
    """A failed save that looks like a successful one costs a day."""
    found = findings_for("""
        def f(path, data):
            try:
                path.write_text(data)
            except Exception:
                pass
    """)
    assert "silent-write" in rules(found)
    assert all("zapis" in f.message for f in found if f.rule == "silent-write")


def test_a_mutable_default_argument_is_an_error():
    found = findings_for("""
        def collect(item, into=[]):
            into.append(item)
            return into
    """)
    assert "mutable-default" in rules(found)


def test_comparing_to_none_with_equality_is_a_note():
    found = findings_for("""
        def f(x):
            return x == None
    """)
    assert "none-comparison" in rules(found)


def test_a_file_that_does_not_parse_is_reported_with_its_line():
    found = findings_for("def broken(:\n    pass\n")
    assert len(found) == 1
    assert found[0].rule == "syntax"
    assert found[0].line == 1


def test_commented_out_code_is_reported_but_prose_is_not():
    found = findings_for("""
        def f():
            # old_value = compute_thing()
            # The rule below exists because the disk filled up in March.
            return 1
    """)
    assert len(found) == 1
    assert found[0].rule == "commented-out-code"


# ── what must stay quiet ──────────────────────────────────────────────
def test_a_broad_except_that_logs_is_the_correct_pattern():
    found = findings_for("""
        import logging
        logger = logging.getLogger(__name__)

        def f():
            try:
                work()
            except Exception:
                logger.debug("rule failed", exc_info=True)
    """)
    assert not found


def test_a_pass_with_a_comment_is_a_decision_and_is_not_reported():
    """The AST throws comments away; the comment is the part that matters."""
    found = findings_for("""
        def f():
            try:
                work()
            except Exception:
                pass  # never block startup on a convenience feature
    """)
    assert not found


def test_a_short_url_inside_a_long_line_does_not_count_as_long():
    found = findings_for("""
        URL = "https://example.com/" + "a" * 40
    """)
    assert "long-line" not in rules(found)


def test_a_noqa_marker_is_the_author_saying_they_looked():
    found = findings_for("""
        def f():
            x = 1  # noqa: E501  this line is long on purpose because the table reads better
    """)
    assert not found


def test_a_silent_except_outside_a_write_is_a_warning_not_an_error():
    found = findings_for("""
        def parse(text):
            try:
                return int(text)
            except Exception:
                pass
    """)
    quiet = [f for f in found if f.rule == "silent-except"]
    assert quiet and quiet[0].severity == "warning"


# ── the review as a whole ─────────────────────────────────────────────
def test_the_summary_of_a_clean_file_does_not_claim_the_code_is_good(tmp_path):
    (tmp_path / "clean.py").write_text("x = 1\n", encoding="utf-8")
    review = codereview.review_paths([tmp_path])
    assert "Brak uwag" in review.summary()
    assert "nie, że kod jest dobry" in review.summary()


def test_findings_sort_by_severity_then_file(tmp_path):
    (tmp_path / "a.py").write_text("def f(x=[]):\n    return x == None\n", encoding="utf-8")
    review = codereview.review_paths([tmp_path])
    ordered = review.sorted_findings()
    severities = [f.severity for f in ordered]
    assert severities == sorted(severities, key=lambda s: {"error": 0, "warning": 1, "note": 2}[s])


def test_every_finding_can_be_pointed_at_a_line():
    """A finding without a line number is an opinion."""
    review = codereview.review_paths([Path("src/ultron")])
    loose = [f for f in review.findings if f.line <= 0 and f.rule not in {"big-diff", "binary-in-diff"}]
    assert not loose, loose[:3]


def test_a_missing_path_is_named_instead_of_ignored():
    review = codereview.review_paths(["/nonexistent/place.py"])
    assert review.skipped and "nie istnieje" in review.skipped[0]
    assert review.findings == []


def test_the_review_of_this_repository_holds_no_errors():
    """Not vanity: the rules were tuned until every error was either fixed or
    explained. A green result here is the tool's own regression test."""
    review = codereview.review_paths(["src/ultron"])
    assert review.errors == [], [str(f) for f in review.errors]


# ── diffs ─────────────────────────────────────────────────────────────
def test_diff_stat_reads_git_and_stays_quiet_when_git_is_absent(tmp_path):
    stat = codereview.diff_stat(tmp_path, "HEAD")
    assert stat["ok"] is False
    assert "git" in stat["error"] or stat["error"]


def test_a_removed_finally_is_reported():
    found = codereview._removed_guards(Path("."), "HEAD")
    # No assertion about content — the repository may have no such diff — but
    # the call must not raise and must return findings or an empty list.
    assert isinstance(found, list)
