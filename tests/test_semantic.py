"""Semantic layer: stemming, trigrams and query expansion.

These exist because Polish recall was measurably broken before them (inflected
forms never matched their base form), so the behaviour is pinned down here.
"""

from __future__ import annotations

import pytest

from ultron.semantic import Embedder, HybridIndex, char_trigrams, expand_query, stem


@pytest.mark.parametrize(
    "inflected,base",
    [
        ("heliosie", "helios"),
        ("bitcoina", "bitcoin"),
        ("raporty", "raport"),
        ("postgresqlu", "postgresql"),
    ],
)
def test_stemming_collapses_polish_inflection(inflected, base):
    assert stem(inflected) == stem(base)


def test_short_words_are_left_alone():
    # Stripping a suffix here would destroy the word, so the stemmer must not.
    assert stem("dom") == "dom"
    assert stem("baza") == "baza"


def test_char_trigrams_are_padded_and_normalised():
    grams = char_trigrams("Abc")
    assert all(len(g) == 3 for g in grams)
    # Padded form is "^abc$": boundary grams start with ^ or end with $.
    assert "^ab" in grams and "bc$" in grams
    assert char_trigrams("ABC") == char_trigrams("abc")


def test_char_trigrams_skip_short_words():
    assert char_trigrams("do it") == []


def test_expand_query_adds_synonyms_without_duplicates():
    expanded = expand_query("gdzie są moje sekrety")
    assert "sekrety" in expanded
    low = expanded.lower()
    assert "hasło" in low or "hasla" in low or "password" in low
    words = expanded.lower().split()
    assert len(words) == len(set(words))


def test_expand_query_is_polish_aware():
    assert "język" in expand_query("w jakim języku").lower() or "jezyk" in expand_query("w jakim języku").lower()
    assert expand_query("") == ""


def test_embedder_is_deterministic_and_normalised():
    embedder = Embedder()
    a = embedder.embed("raport tygodniowy")
    b = embedder.embed("raport tygodniowy")
    assert a == b
    magnitude = sum(x * x for x in a) ** 0.5
    assert magnitude == pytest.approx(1.0, abs=1e-6)


def test_embedder_prefers_token_overlap():
    embedder = Embedder()
    query = embedder.embed("raport")
    close = embedder.embed("raport tygodniowy")
    far = embedder.embed("bitcoin cena")

    def cosine(u, v):
        return sum(x * y for x, y in zip(u, v))

    assert cosine(query, close) > cosine(query, far)


def test_hybrid_index_retrieves_inflected_match():
    index = HybridIndex()
    index.add("d1", "baza danych Helios działa na PostgreSQL")
    index.add("d2", "ulubiony kolor to zielony")
    results = index.search("heliosie", limit=2)   # inflected query form
    assert results
    assert "helios" in results[0][1].text.lower()


def test_hybrid_index_scores_are_sorted():
    index = HybridIndex()
    index.add("d1", "raport tygodniowy")
    index.add("d2", "cena bitcoina")
    scores = [score for score, _ in index.search("raport", limit=2)]
    assert scores == sorted(scores, reverse=True)


def test_hybrid_index_respects_limit():
    index = HybridIndex()
    for i in range(10):
        index.add(f"d{i}", f"dokument numer {i} o raportach")
    assert len(index.search("raport", limit=3)) == 3


def test_hybrid_index_len():
    index = HybridIndex()
    assert len(index) == 0
    index.add("d1", "cokolwiek")
    assert len(index) == 1


def test_index_empty_query_returns_nothing():
    index = HybridIndex()
    index.add("d1", "cokolwiek")
    # An empty query must not fall back to "return everything".
    results = index.search("   ")
    assert all(score <= 0.001 for score, _ in results)
