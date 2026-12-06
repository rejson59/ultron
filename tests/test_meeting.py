"""A meeting record is read by somebody who was not there.

That is the whole test: does the output let a person who missed the meeting know
what was decided and who owes what. Every case below is a sentence that a
summarising model would smooth into a paragraph and lose.
"""

from __future__ import annotations

from ultron import meeting


TRANSCRIPT = """[10:02] Marta: Zaczynamy. Zostajemy przy SQLite na tę wersję, migrations robi Marek.
[10:05] Marek: Dobrze, przygotuję migrację do piątku.
[10:07] Anna: A co z wydajnością przy 100 tysiącach rekordów?
[10:09] Marta: Sprawdzimy to osobno. I'll write the benchmark next week.
[10:14] Marek: We're going with Postgres later, but not now.
"""


def test_a_decision_is_found_in_polish():
    rec = meeting.record(TRANSCRIPT)
    assert any("SQLite" in d.text for d in rec.decisions)


def test_a_decision_is_found_in_english():
    rec = meeting.record(TRANSCRIPT)
    assert any("Postgres" in d.text for d in rec.decisions)


def test_a_commitment_is_found_with_its_owner():
    rec = meeting.record(TRANSCRIPT)
    migration = [a for a in rec.actions if "migracj" in a.text]
    assert migration
    assert migration[0].speaker == "Marek"
    assert "piątk" in migration[0].text


def test_an_english_commitment_in_a_polish_meeting_is_still_found():
    """Mixed-language meetings are the normal case, not the exception."""
    rec = meeting.record(TRANSCRIPT)
    assert any("benchmark" in a.text for a in rec.actions)


def test_an_open_question_is_kept_because_somebody_has_to_answer_it():
    rec = meeting.record(TRANSCRIPT)
    assert any("wydajnością" in q.text for q in rec.questions)


def test_a_musing_is_not_a_commitment():
    """`Może warto by pomyśleć` names no owner and no time. Turning it into a
    task is how a meeting record fills with things nobody agreed to."""
    rec = meeting.record("Anna: Może warto by też pomyśleć o indeksach.")
    assert rec.actions == []


def test_a_hedged_commitment_is_found_but_marked_weak():
    """`I'll probably write it` is a commitment-shaped sentence. It is worth
    showing and not worth putting in a ticket without asking."""
    rec = meeting.record("Marek: I'll probably send the report tomorrow.")
    assert rec.actions, "the sentence is found"
    assert rec.actions[0].weak, "and marked as a maybe"


def test_the_same_sentence_is_not_reported_twice():
    rec = meeting.record("Marta: Zostajemy przy SQLite.\nMarta: Zostajemy przy SQLite.")
    assert len(rec.decisions) == 1


def test_turns_show_who_dominated_the_room():
    """A meeting where one person has 80% of the turns is a different meeting
    than the transcript suggests."""
    text = "\n".join(["Marek: " + "bla bla bla."] * 9 + ["Anna: zgadzam się."])
    rec = meeting.record(text)
    assert rec.turns["Marek"] > rec.turns["Anna"]
    assert any("Marek" in step and "%" in step for step in meeting.advise(rec))


def test_an_unowned_action_is_flagged():
    rec = meeting.record("Action item: write the migration guide")
    advice = " ".join(meeting.advise(rec))
    assert "nie ma przypisanej osoby" in advice


def test_timestamps_are_kept_so_a_quote_can_be_found_again():
    rec = meeting.record(TRANSCRIPT)
    assert rec.decisions[0].stamp == "10:02"


def test_the_record_reads_as_something_you_can_paste_into_a_ticket():
    rec = meeting.record(TRANSCRIPT, title="Spotkanie o bazie")
    text = rec.as_text()
    assert "Spotkanie o bazie" in text
    assert "Decyzje:" in text
    assert "Do zrobienia:" in text
    assert "Otwarte pytania:" in text
    assert "Uczestnicy:" in text


def test_an_empty_transcript_says_it_is_empty_not_that_nothing_happened():
    rec = meeting.record("")
    assert "Pusty zapis" in rec.summary()


def test_a_transcript_with_no_findings_does_not_claim_a_quiet_meeting():
    rec = meeting.record("Marek: dzień dobry\nAnna: dzień dobry")
    assert "reguły nic nie złapały" in rec.summary()


def test_advice_says_to_read_it_anyway():
    rec = meeting.record(TRANSCRIPT)
    assert any("przeczytaj" in step.lower() for step in meeting.advise(rec))


def test_a_saved_transcript_can_be_read_from_disk(tmp_path):
    path = tmp_path / "spotkanie.txt"
    path.write_text(TRANSCRIPT, encoding="utf-8")
    rec = meeting.from_file(str(path))
    assert rec.title == "spotkanie"
    assert rec.decisions


def test_the_record_serialises_for_the_agent_and_the_cli():
    payload = meeting.record(TRANSCRIPT, title="x").to_dict()
    assert {"title", "summary", "actions", "decisions", "questions", "turns"} <= set(payload)
    assert payload["actions"][0]["speaker"]
    assert payload["actions"][0]["rule"]


def test_speaker_names_with_more_than_four_words_are_not_names():
    """`Note: this is important` is not a speaker called "Note" — it is a word
    with a colon after it, and treating it as a name loses the sentence."""
    rec = meeting.record("Note: this is important for the migration to work correctly")
    assert "note" not in {k.lower() for k in rec.turns}


# ── the CLI ───────────────────────────────────────────────────────────
def test_the_cli_prints_a_record_a_person_can_read(tmp_path, capsys):
    from ultron.cli import main

    path = tmp_path / "spotkanie.txt"
    path.write_text(TRANSCRIPT, encoding="utf-8")
    assert main(["meeting", str(path), "--title", "Baza"]) == 0
    out = capsys.readouterr().out
    assert "Baza" in out
    assert "Decyzje:" in out and "SQLite" in out
    assert "Do zrobienia:" in out and "piątk" in out
    assert "Uczestnicy:" in out


def test_the_cli_reads_stdin_when_no_file_is_given(monkeypatch, capsys):
    """Piping a transcript is the normal way to use it — nobody wants to save a
    file to paste text."""
    import io

    from ultron.cli import main

    monkeypatch.setattr("sys.stdin", io.StringIO(TRANSCRIPT))
    assert main(["meeting"]) == 0
    assert "Decyzje:" in capsys.readouterr().out
