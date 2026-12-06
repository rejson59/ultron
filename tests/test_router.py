"""The fast path must be fast, but first it must be right.

A wrong match is worse than a slow one: it performs an action the user did not
ask for. So half of these tests assert what the router refuses.
"""

from __future__ import annotations

import pytest

from ultron.router import describe_rules, route


def test_mechanical_requests_are_answered_without_a_model():
    cases = {
        "ile jest wolnego ramu": "system_control",
        "Ile wolnej pamięci?": "system_control",
        "jaki mam adres ip": "net_scan",
        "co jest w mojej sieci": "net_scan",
        "co jest na ekranie": "screen_look",
        "pamiętasz jak nazywa się moja firma?": "notes_search",
        "przełącz na okno Chrome": "window_control",
        "jaki jest poziom baterii": "system_control",
        "posprzątaj folder Pobrane": "file_organize",
    }
    for message, skill in cases.items():
        hit = route(message)
        assert hit is not None, message
        assert hit.skill == skill, f"{message} -> {hit.skill}, expected {skill}"


def test_polish_diacritics_do_not_change_the_result():
    for spelling in ("posprzątaj folder", "posprzataj folder", "SPRZĄTAJ FOLDER"):
        hit = route(spelling.lower())
        assert hit is not None and hit.skill in ("file_organize", "file_search")


def test_questions_that_need_a_model_are_left_alone():
    for message in (
        "napisz wiersz o jesieni",
        "wytłumacz mi czym jest fotosynteza",
        "porównaj te dwa podejścia do architektury",
        "what do you think about this design",
        "opowiedz mi historię Krakowa",
    ):
        assert route(message) is None, message


def test_arguments_are_never_the_verb_itself():
    """The classic routing bug: 'open spotify' -> target='open spotify'."""
    hit = route("otwórz Spotify")
    assert hit is not None
    assert hit.args["target"] == "spotify"

    hit = route("open Spotify on my pc")
    assert hit is not None and hit.args["target"] == "spotify"


def test_the_note_text_keeps_its_diacritics():
    hit = route("zapisz notatkę: kupić kawę")
    assert hit is not None
    assert "kupić" in hit.args["text"], "extraction must not use the folded copy"


def test_tidying_a_folder_is_a_dry_run_unless_asked():
    preview = route("posprzątaj folder Pobrane")
    assert preview.args["dry_run"] is True
    real = route("posprzątaj folder Pobrane i zrób to naprawdę")
    assert real.args["dry_run"] is False


def test_every_rule_points_at_a_declared_permission():
    from ultron.permissions import BY_ID

    for rule in describe_rules():
        for permission in rule["requires"]:
            assert permission in BY_ID, f"{rule['skill']} wants unknown {permission}"


def test_every_rule_names_a_skill_that_exists():
    from pathlib import Path

    builtin = Path(__file__).resolve().parent.parent / "src" / "ultron" / "skills" / "builtin"
    available = {p.name for p in builtin.iterdir() if p.is_dir()}
    for rule in describe_rules():
        assert rule["skill"] in available, f"rule points at missing skill {rule['skill']}"


def test_rules_are_not_so_greedy_they_swallow_advice():
    # These all contain a trigger word but are questions ABOUT something.
    assert route("how much memory does a transformer need") is None
    assert route("dlaczego komputer jest taki wolny") is None


def test_undo_is_routed_locally_and_counts_steps():
    """Saying "cofnij" must not cost a round trip — and must not match anything else."""
    from ultron.router import route

    assert route("cofnij to").skill == "undo"
    assert route("cofnij to").args == {"steps": 1}
    assert route("cofnij 3").args == {"steps": 3}
    assert route("cofnij trzy").args == {"steps": 3}
    assert route("undo").args == {"steps": 1}
    assert route("przywróć").skill == "undo"
    assert route("cofnij 99").args["steps"] <= 12, "a typo must not unroll the whole session"


def test_undo_does_not_swallow_unrelated_words():
    from ultron.router import route

    for text in ("cofnij się do poprzedniego rozdziału i opowiedz", "nie cofaj tego"):
        hit = route(text)
        assert hit is None or hit.skill != "undo", text


# ── the everyday three ────────────────────────────────────────────────────
# These are the questions an assistant gets every day. They must route without
# a model, and they must route *correctly*: a weather question sent to the
# calendar is worse than no answer, because it looks like an answer.
@pytest.mark.parametrize(
    "message,skill,expected",
    [
        ("jaka pogoda w Krakowie", "weather", {"place": "krakowie"}),
        ("jaka pogoda we Wrocławiu", "weather", {"place": "wrocławiu"}),
        ("pogoda na jutro", "weather", {"place": ""}),
        ("prognoza pogody na kilka dni", "weather", {"days": 3}),
        ("what is the weather in Warsaw", "weather", {}),
        ("co mam w kalendarzu", "calendar", {"action": "list"}),
        ("co mam dziś w planach", "calendar", {"action": "list", "days": 1}),
        ("zaplanuj dentysta jutro 15:00", "calendar", {"action": "add", "title": "dentysta"}),
        ("kto to był Kopernik", "web_search", {"query": "kopernik"}),
        ("co to jest fotosynteza", "web_search", {"query": "fotosynteza"}),
        ("kiedy urodził się Piłsudski", "web_search", {"query": "piłsudski"}),
        ("znajdź w sieci przepis na sernik", "web_search", {"query": "przepis na sernik"}),
        ("znajdź plik raport.txt", "file_search", {"query": "plik raport.txt"}),
        ("otwórz spotify", "app_launch", {"target": "spotify"}),
    ],
)
def test_the_everyday_questions_reach_the_right_skill(message, skill, expected):
    hit = route(message)
    assert hit is not None, f"{message!r} fell through to the model"
    assert hit.skill == skill, f"{message!r} went to {hit.skill}, not {skill}"
    for key, value in expected.items():
        assert hit.args.get(key) == value, f"{message!r}: {key}={hit.args.get(key)!r}, wanted {value!r}"


def test_a_weather_time_word_is_not_a_city():
    """"pogoda na jutro" once asked open-meteo about a city called Tomorrow."""
    hit = route("pogoda na jutro")
    assert hit is not None
    assert hit.args["place"] == "", "a day is not a place"


def test_a_place_keeps_its_diacritics():
    """A slice across a fold cut "Wrocławiu" to "wroc", which resolves to nothing."""
    hit = route("jaka pogoda we Wrocławiu")
    assert hit is not None
    assert hit.args["place"] == "wrocławiu"


def test_planning_without_a_time_is_a_conversation_not_an_event():
    """There is no hour in "zaplanuj wakacje", and guessing one would be wrong."""
    hit = route("zaplanuj wakacje")
    assert hit is None, "an appointment was invented out of a sentence with no time"


def test_a_search_verb_with_a_file_is_not_a_web_search():
    """The same verb, two targets: the noun decides, not the verb."""
    assert route("znajdź plik raport.txt").skill == "file_search"
    assert route("znajdź w sieci fotosynteza").skill == "web_search"


def test_the_new_rules_are_declared_in_the_command_book_view():
    """`ultron routes` is how a user discovers what works without a model."""
    described = {rule["skill"] for rule in describe_rules()}
    assert {"weather", "calendar", "web_search"} <= described
