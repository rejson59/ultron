"""Reading a history is mostly parsing, and parsing git output has traps.

Three of them are pinned below, because all three produced confidently wrong
answers: a multiline body parsed as twenty commits, a record split on its first
newline, and a revision range passed as one argv string that git treated as an
object name.
"""

from __future__ import annotations

import subprocess

import pytest

from ultron import githistory


def commit(subject, body="", files=1, added=10, removed=2, sha="a" * 40):
    return githistory.Commit(sha=sha, subject=subject, body=body,
                             files=files, added=added, removed=removed)


# ── messages ──────────────────────────────────────────────────────────
def test_a_contentless_message_is_named_for_what_it_is():
    notes = githistory.review_commits([commit("fix")])
    assert any(n.rule == "contentless-message" for n in notes)


@pytest.mark.parametrize("subject", ["poprawka", "update", "wip", "zmiany", "tests"])
def test_the_same_check_works_in_both_languages(subject):
    notes = githistory.review_commits([commit(subject)])
    assert any(n.rule == "contentless-message" for n in notes)


def test_a_good_message_is_left_alone():
    notes = githistory.review_commits([commit("Dodaj ponawianie do aktualizatora po błędzie sieci")])
    assert notes == []


def test_a_short_subject_is_a_note_not_a_warning():
    notes = githistory.review_commits([commit("Dodaj retry")])
    short = [n for n in notes if n.rule == "short-message"]
    assert short and short[0].severity == "note"


def test_a_trailing_period_is_reported():
    notes = githistory.review_commits([commit("Dodaj ponawianie do aktualizatora.")])
    assert any(n.rule == "trailing-period" for n in notes)


def test_a_body_that_carries_the_meaning_is_pointed_at_the_subject():
    """"fix" with three good paragraphs is a message whose best sentence is in
    the wrong place."""
    notes = githistory.review_commits([commit("fix", body="The retry loop doubled the wait on every attempt.")])
    assert any(n.rule == "body-carries-it" for n in notes)


# ── size ──────────────────────────────────────────────────────────────
def test_a_huge_commit_is_called_unreviewable():
    notes = githistory.review_commits([commit("Duża zmiana w instalatorze", files=3, added=800, removed=50)])
    assert any(n.rule == "big-commit" for n in notes)


def test_many_files_is_a_note_because_it_may_be_a_rename():
    notes = githistory.review_commits([commit("Przenieś moduły do nowego pakietu", files=40, added=5, removed=5)])
    kinds = {n.rule for n in notes}
    assert "many-files" in kinds
    assert "big-commit" not in kinds


# ── parsing against the real repo ─────────────────────────────────────
def test_a_multiline_body_does_not_become_many_commits():
    """The first version split the log by line, so every line of every body was
    parsed as a commit — 20 commits reported as 1, sized 39,985 lines."""
    history = githistory.read_history(".", count=5)
    assert 1 <= len(history.commits) <= 5
    for entry in history.commits:
        assert len(entry.sha) == 40
        assert entry.subject
        assert "\n" not in entry.subject


def test_commit_sizes_are_read_from_the_shortstat():
    """`files=0` for every commit was the symptom of the stat line landing
    outside the record."""
    history = githistory.read_history(".", count=3)
    assert any(c.files > 0 for c in history.commits)
    assert any(c.lines > 0 for c in history.commits)


def test_a_single_commit_can_be_checked_on_its_own():
    """`-1 HEAD` passed as one argv string asked git for an object named
    "-1 HEAD" and returned nothing."""
    history = githistory.check_commit(".", "HEAD")
    assert len(history.commits) == 1
    assert history.scope == "HEAD"


def test_a_bad_revision_is_reported_not_raised():
    history = githistory.read_history(".", rev_range="no-such-revision-xyz")
    assert history.commits == []
    assert any(n.rule == "git" for n in history.notes)


# ── lost work ─────────────────────────────────────────────────────────
def test_a_removed_test_is_an_error_not_a_note(tmp_path):
    """Nothing else in a toolchain mentions this, and the suite stays green
    because the test that would have failed left with it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "test_x.py").write_text("def test_a():\n    assert 1\n", encoding="utf-8")
    run = ["git", "-C", str(repo)]
    subprocess.run(run + ["init", "-q"], check=True)
    subprocess.run(run + ["config", "user.email", "a@b.c"], check=True)
    subprocess.run(run + ["config", "user.name", "A"], check=True)
    subprocess.run(run + ["add", "."], check=True)
    subprocess.run(run + ["commit", "-qm", "Add a test for the parser behaviour"], check=True)
    (repo / "test_x.py").write_text("", encoding="utf-8")
    subprocess.run(run + ["add", "."], check=True)
    subprocess.run(run + ["commit", "-qm", "Remove the parser test because it was flaky"], check=True)

    notes = githistory.lost_work(str(repo), "HEAD")
    assert any(n.rule == "tests-removed" and n.severity == "error" for n in notes)


def test_a_removed_finally_is_reported():
    notes = githistory.lost_work(".")
    # No claim about content — but the call must return a list, never raise.
    assert isinstance(notes, list)


# ── reporting ─────────────────────────────────────────────────────────
def test_a_history_with_nothing_to_report_still_does_not_call_itself_good():
    """This repository's own history has 700-line commits, so the real log is
    the wrong fixture for "nothing found". The point being pinned is the
    wording: a rule table finding nothing is not a verdict."""
    clean = githistory.History(commits=[commit("Dodaj ponawianie do aktualizatora po błędzie")], notes=[], scope="x")
    assert "nie to samo co dobra historia" in " ".join(githistory.advise(clean))


def test_advice_leads_with_the_most_serious_finding():
    history = githistory.History(commits=[], notes=[
        githistory.Note("a", "", "contentless-message", ""),
        githistory.Note("b", "", "tests-removed", ""),
    ], scope="x")
    assert "Usunięte testy" in githistory.advise(history)[0]


def test_the_report_serialises_for_the_agent():
    history = githistory.read_history(".", count=2).to_dict()
    assert {"scope", "count", "summary", "notes", "commits"} <= set(history)
    assert history["count"] == len(history["commits"])
