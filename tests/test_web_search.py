"""Web search that cites, or says it does not know.

The failure this file guards against is the expensive one: a plausible answer
with no source. Every success path must carry ``url`` and ``source``, and every
failure must be a sentence rather than an exception or an empty dict.
"""

from __future__ import annotations

import pytest

from ultron import web_search

WIKI_REPLY = {
    "query": {
        "pages": {
            "1234": {
                "title": "Fotosynteza",
                "extract": "Fotosynteza to proces, w którym rośliny przekształcają światło w energię chemiczną.",
                "fullurl": "https://pl.wikipedia.org/wiki/Fotosynteza",
            }
        }
    }
}

WIKIDATA_SEARCH = {"search": [{"id": "Q2", "label": "Ziemia"}]}
WIKIDATA_ENTITY = {
    "entities": {
        "Q2": {
            "labels": {"pl": {"value": "Ziemia"}},
            "descriptions": {"pl": {"value": "trzecia planeta Układu Słonecznego"}},
            "claims": {
                "P1082": [{"mainsnak": {"datavalue": {"value": {"amount": "+8000000000"}}}}],
                "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q525"}}}}],
            },
        }
    }
}


def _router(wiki=None, data=None, error=None):
    def fake(url, *, timeout=12.0):
        if error:
            raise error
        if "wikidata.org/w/api" in url:
            return data or WIKIDATA_SEARCH
        if "EntityData" in url:
            return WIKIDATA_ENTITY
        return wiki or WIKI_REPLY

    return fake


def test_a_wikipedia_answer_carries_its_source(monkeypatch):
    """The whole point: an answer you can go and check."""
    monkeypatch.setattr(web_search, "_get_json", _router())
    result = web_search.wikipedia("fotosynteza")
    assert result["ok"] is True
    assert result["title"] == "Fotosynteza"
    assert "rośliny" in result["extract"]
    assert result["url"] == "https://pl.wikipedia.org/wiki/Fotosynteza"
    assert result["source"].startswith("Wikipedia")


def test_the_first_language_is_tried_before_falling_back_to_english(monkeypatch):
    """A Polish user asking a Polish question should get the Polish article."""
    seen = []

    def fake(url, *, timeout=12.0):
        seen.append(url)
        return WIKI_REPLY

    monkeypatch.setattr(web_search, "_get_json", fake)
    web_search.wikipedia("fotosynteza", language="pl")
    assert "pl.wikipedia.org" in seen[0]
    assert len(seen) == 1, "no fallback when the first language answers"


def test_an_english_fallback_happens_when_the_first_language_is_empty(monkeypatch):
    def fake(url, *, timeout=12.0):
        if "pl.wikipedia" in url:
            return {"query": {"pages": {}}}
        return {"query": {"pages": {"1": {"title": "Photosynthesis", "extract": "The process...", "fullurl": "https://en.wikipedia.org/wiki/Photosynthesis"}}}}

    monkeypatch.setattr(web_search, "_get_json", fake)
    result = web_search.wikipedia("photosynthesis", language="pl")
    assert result["language"] == "en"


def test_wikidata_returns_named_facts_not_property_codes(monkeypatch):
    """'P1082: +8000000000' is not an answer; 'populacja: 8000000000' is."""
    monkeypatch.setattr(web_search, "_get_json", _router())
    result = web_search.wikidata("Ziemia")
    assert result["title"] == "Ziemia"
    names = [fact["property"] for fact in result["facts"]]
    assert "populacja" in names
    assert not any(name.startswith("P1") for name in names)


def test_a_fact_question_goes_to_wikidata_first(monkeypatch):
    """'kiedy urodził się' wants a date, not a biography."""
    calls = []

    def fake(url, *, timeout=12.0):
        calls.append(url)
        if "wikidata.org/w/api" in url:
            return WIKIDATA_SEARCH
        if "EntityData" in url:
            return WIKIDATA_ENTITY
        return WIKI_REPLY

    monkeypatch.setattr(web_search, "_get_json", fake)
    result = web_search.search("kiedy urodziła się Maria Skłodowska")
    assert result["kind"] == "facts"
    assert any("wikidata" in url for url in calls)


def test_an_encyclopedia_question_goes_to_wikipedia_first(monkeypatch):
    monkeypatch.setattr(web_search, "_get_json", _router())
    result = web_search.search("co to jest fotosynteza")
    assert result["kind"] == "encyclopedia"


def test_no_network_is_a_sentence_that_explains_the_refusal(monkeypatch):
    """The reason matters: 'I will not answer from memory' is the promise."""
    error = web_search.SearchError("brak sieci — nie mogę sprawdzić, więc nie odpowiadam z pamięci.")
    monkeypatch.setattr(web_search, "_get_json", _router(error=error))
    with pytest.raises(web_search.SearchError) as info:
        web_search.wikipedia("cokolwiek")
    assert "nie odpowiadam z pamięci" in str(info.value)


def test_a_failed_fact_lookup_falls_back_to_prose(monkeypatch):
    """Better an article than nothing — as long as the source is still shown."""
    def fake(url, *, timeout=12.0):
        if "wikidata" in url:
            raise web_search.SearchError("Wikidata nie zna")
        return WIKI_REPLY

    monkeypatch.setattr(web_search, "_get_json", fake)
    result = web_search.search("kiedy fotosynteza", mode="facts")
    assert result["kind"] == "encyclopedia"
    assert result["url"]


def test_an_empty_query_is_refused_before_any_traffic(monkeypatch):
    def forbidden(url, *, timeout=12.0):
        raise AssertionError("no request should be made for an empty query")

    monkeypatch.setattr(web_search, "_get_json", forbidden)
    with pytest.raises(web_search.SearchError):
        web_search.wikipedia("   ")


def test_answer_text_always_ends_with_the_source(monkeypatch):
    monkeypatch.setattr(web_search, "_get_json", _router())
    text = web_search.answer_text(web_search.wikipedia("fotosynteza"))
    assert "Wikipedia" in text
    assert "https://" in text


def test_answer_text_for_a_failure_is_the_reason():
    text = web_search.answer_text({"ok": False, "error": "brak sieci"})
    assert text == "brak sieci"
