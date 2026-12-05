"""Does a request look like several steps, or one?

The point of these tests is as much about the *negatives* as the positives. A
detector that fires on everything is worse than none: it teaches the model to
write plans for "open Spotify", which is slower and more failure-prone than the
single call the router would have made.
"""

from ultron import complexity


# ── requests that are genuinely several steps ─────────────────────────────
def test_three_actions_in_one_sentence_wants_a_plan():
    result = complexity.assess(
        "rozpakuj archiwum, zmien nazwy plikow i przenies je do Dokumentow"
    )
    assert result.wants_plan
    assert result.action_clauses >= 3


def test_sequence_words_push_it_over_the_line():
    # Two actions plus "after that": the second depends on the first.
    result = complexity.assess("znajdz duze pliki, a potem je zarchiwizuj")
    assert result.wants_plan
    assert "sequenced" in result.reasons


def test_a_conditional_cannot_be_one_call():
    result = complexity.assess("jesli na dysku jest mniej niz 10 GB, usun stare logi")
    assert result.wants_plan
    assert "conditional" in result.reasons


def test_repeating_a_change_over_an_unknown_list_wants_a_plan():
    """Iteration counts when the verb changes things, not when it reads.

    "delete every file older than a month" needs one action per file, and the
    list is not known until the first step runs. "check every file's size" is
    one query — see the negative test below.
    """
    result = complexity.assess("usun kazdy plik starszy niz miesiac z Pobranych")
    assert result.wants_plan
    assert "repeats over a list" in result.reasons


def test_a_read_only_sweep_is_a_query_not_a_loop():
    """The trap: an iteration word over a searchable set is still one search."""
    result = complexity.assess("sprawdz rozmiar kazdego pliku w Pobranych")
    assert not result.wants_plan, result.reasons


def test_english_works_too():
    result = complexity.assess(
        "unzip the archive, rename the files and then move them to Documents"
    )
    assert result.wants_plan


# ── requests that are one action, however long ────────────────────────────
def test_a_single_verb_with_many_filters_is_one_search():
    """The false positive that a naive conjunction counter produces.

    "every ... that ... in ..." contains an iteration word, but the whole
    sentence is one filtered search. It must not be turned into a plan.
    """
    result = complexity.assess(
        "znajdz kazdy PDF wiekszy niz 10 MB w Pobranych, ktory wspomina faktury"
    )
    assert not result.wants_plan, result.reasons


def test_a_short_command_is_never_a_plan():
    for message in ("otworz Spotify", "open the calculator", "wycisz dzwiek"):
        assert not complexity.assess(message).wants_plan, message


def test_a_long_polite_request_is_still_one_action():
    result = complexity.assess(
        "hej, moglbys prosze sprawdzic ile miejsca zostalo na wszystkich dyskach "
        "w tym komputerze i dac mi znac, bo zastanawiam sie nad przeniesieniem "
        "kilku duzych folderow na zewnetrzny dysk, ktory mam podlaczony od tygodnia"
    )
    # One verb ("sprawdzic"), so one action, however many words surround it.
    assert result.action_clauses <= 2
    assert not result.wants_plan, (result.score, result.reasons)


def test_empty_input_is_a_zero_without_crashing():
    for message in ("", "   ", None):
        result = complexity.assess(message or "")
        assert result.score == 0
        assert not result.wants_plan


# ── the contract callers rely on ──────────────────────────────────────────
def test_the_hint_is_empty_for_simple_requests():
    """A one-line command must pay nothing for this check."""
    assert complexity.hint("otworz Spotify") == ""
    assert complexity.hint("open Calculator") == ""


def test_the_hint_names_the_tool_and_speaks_both_languages():
    message = "rozpakuj archiwum, zmien nazwy i przenies pliki do Dokumentow"
    assert "ultron_plan" in complexity.hint(message, "pl")
    assert "ultron_plan" in complexity.hint(message, "en")


def test_explain_is_a_sentence_not_a_log_line():
    result = complexity.assess("rozpakuj archiwum, zmien nazwy i przenies pliki")
    text = result.explain("pl")
    assert "krok" in text
    # A count is worded, not printed as a bare digit: this string can be shown
    # in the interface, and "3 actions" reads like a debug log.
    assert not any(ch.isdigit() for ch in text)
    assert not any(ch.isdigit() for ch in result.explain("en"))


def test_score_is_deterministic():
    """Same input, same output: it goes into a prompt, so it must not wobble."""
    message = "sprawdz dyski, potem zarchiwizuj najwieksze foldery i wyslij raport"
    assert complexity.assess(message).to_dict() == complexity.assess(message).to_dict()


def test_threshold_is_documented_and_used():
    result = complexity.assess("znajdz pliki, a potem je zarchiwizuj")
    assert result.to_dict()["threshold"] == complexity.PLAN_THRESHOLD
    assert result.wants_plan == (result.score >= complexity.PLAN_THRESHOLD)


# ── real sentences, the ones a user actually types ───────────────────────
def test_two_verbs_in_one_sentence_reach_the_threshold():
    """"prepare the report and email it to me" cannot be one call.

    Found by testing sentences rather than patterns: the verb list was missing
    `zorganizuj`, `posortuj`, `powiedz`, `przygotuj`, so an obvious three-step
    request scored zero and this two-step one scored two.
    """
    for message in (
        "zorganizuj mi Pobrane, posortuj po typie i powiedz co przeniosles",
        "przygotuj raport z ostatniego tygodnia i wyslij mi go mailem",
    ):
        assert complexity.assess(message).wants_plan, message


def test_the_everyday_commands_stay_quiet():
    """Zero false alarms on the ten things a person says most often."""
    for message in (
        "otworz przegladarke",
        "jaka jest pogoda",
        "wylacz komputer za 10 minut",
        "pokaz mi pliki w Pobranych",
        "zmien tapete na ten obrazek",
        "ile mam miejsca na dysku",
        "usun kosz",
        "zapisz notatke",
        "co robilismy wczoraj",
        "przypomnij mi o spotkaniu",
    ):
        assert not complexity.assess(message).wants_plan, message


def test_the_detector_works_in_both_languages_or_neither():
    """It was written for Polish and silently useless in English.

    The same three-step request scored 4 in Polish and 0 in English, because
    the verb list was monolingual. A half-working detector is worse than none:
    the agent plans for some users and plods for others.
    """
    pairs = [
        ("clean up Downloads, sort by type and tell me what moved",
         "zorganizuj Pobrane, posortuj po typie i powiedz co przeniosles"),
        ("prepare the report and email it to me",
         "przygotuj raport i wyslij mi go mailem"),
        ("find duplicates and delete them",
         "znajdz duplikaty i usun je"),
    ]
    for en, pl in pairs:
        assert complexity.assess(en).wants_plan == complexity.assess(pl).wants_plan, (en, pl)
        assert complexity.assess(en).wants_plan, en


def test_english_small_talk_stays_quiet():
    for message in ("open spotify", "what is the weather", "check my disk space"):
        assert not complexity.assess(message).wants_plan, message


def test_guess_language_reads_the_message_not_a_setting():
    """There is no ui_language setting; the message itself says which to use."""
    assert complexity.guess_language("rozpakuj archiwum i przenies pliki") == "pl"
    assert complexity.guess_language("unzip the archive and move the files") == "en"
    # A Polish sentence without diacritics still has Polish function words.
    assert complexity.guess_language("znajdz pliki ktory wspomina faktury") == "pl"
    # Short and ambiguous: English is the safer default for a one-word message.
    assert complexity.guess_language("spotify") == "en"


def test_iteration_only_counts_when_it_changes_something():
    """The distinction the detector depends on, asserted directly.

    A read-only verb with "every" is a query over a result set; a mutating verb
    is a loop over a list nobody knows the length of until the first step runs.
    """
    assert complexity._iterates_over_items("usun kazdy plik starszy niz miesiac") is True
    assert complexity._iterates_over_items("sprawdz rozmiar kazdego pliku") is False
    # No iteration word at all, so the question does not arise.
    assert complexity._iterates_over_items("usun ten plik") is False
