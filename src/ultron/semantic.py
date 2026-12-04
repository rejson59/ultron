"""Hybrid recall: lexical (BM25) + semantic (hashed embeddings + cosine).

Why not a vector database: Ultron must run inside a PyInstaller build with no
server dependencies. This module implements the two halves that matter —
BM25 ranking for exact terms, and a deterministic hashed bag-of-words
embedding for fuzzy similarity — in pure Python, in-process, with no model
download and no index files.

The hybrid score is ``0.55 * bm25_norm + 0.45 * cosine`` by default, and the
weights are a parameter because different queries want different mixes
(identifiers want lexical; paraphrases want semantic).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Sequence, Tuple

_TOKEN_RE = re.compile(r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ_]+")
_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "at", "for", "with",
    "is", "are", "was", "were", "be", "it", "this", "that", "as", "by", "from",
    "i", "you", "we", "they", "my", "your", "me", "us", "do", "does", "did",
}


def tokenize(text: str) -> List[str]:
    """Lowercase word tokens, light Polish/English stemming, stopword removal."""
    words = [w.lower() for w in _TOKEN_RE.findall(text or "")]
    out: List[str] = []
    for w in words:
        if len(w) < 2 or w in _STOP:
            continue
        out.append(stem(w))
    return out


# Polish and English inflections, longest first. Only stripped when a stem of
# at least 4 characters remains, so "heliosie" -> "helios" but "baza" stays.
_SUFFIXES = (
    "owania", "eniami", "aniami", "owanie", "eniu", "eniem", "aniem", "ować",
    "enia", "anie", "iami", "ach", "ami", "owie", "ego", "emu", "ów", "om",
    "ing", "ies", "ers", "ie", "em", "im", "ym", "ej", "ą", "ę", "u", "y", "a",
)


def stem(word: str) -> str:
    """A deliberately small suffix stripper — enough to match inflections."""
    for suffix in _SUFFIXES:
        if len(word) > len(suffix) + 4 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def char_trigrams(text: str) -> List[str]:
    """Character 3-grams of padded words: catches morphological variation."""
    grams: List[str] = []
    for word in _TOKEN_RE.findall((text or "").lower()):
        if len(word) < 3:
            continue
        padded = f"^{word}$"
        for i in range(len(padded) - 2):
            grams.append(padded[i : i + 3])
    return grams


class Embedder:
    """Deterministic hashed bag-of-words embedding (no model, no network)."""

    def __init__(self, dimensions: int = 512):
        self.dimensions = dimensions
        self._cache: Dict[str, List[float]] = {}

    def embed(self, text: str) -> List[float]:
        cached = self._cache.get(text)
        if cached is not None:
            return cached
        vec = [0.0] * self.dimensions
        for token in tokenize(text):
            # two independent hashes reduce collision damage
            h1 = hash_stable(token) % self.dimensions
            h2 = hash_stable(token + "#") % self.dimensions
            vec[h1] += 1.0
            vec[h2] += 0.5
        for gram in char_trigrams(text):
            vec[hash_stable("g:" + gram) % self.dimensions] += 0.25
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        vec = [v / norm for v in vec]
        if len(self._cache) > 4096:
            self._cache.clear()
        self._cache[text] = vec
        return vec


def hash_stable(text: str) -> int:
    """FNV-1a — stable across processes, unlike hash()."""
    h = 0x811C9DC5
    for byte in text.encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


@dataclass
class IndexedDoc:
    doc_id: str
    text: str
    payload: dict


class HybridIndex:
    """BM25 over an in-memory corpus with a semantic re-rank."""

    def __init__(self, k1: float = 1.5, b: float = 0.75, embedder: Embedder | None = None):
        self.k1 = k1
        self.b = b
        self.embedder = embedder or Embedder()
        self.docs: List[IndexedDoc] = []
        self._tokens: List[List[str]] = []
        self._vectors: List[List[float]] = []
        self._df: Dict[str, int] = {}
        self._avgdl = 0.0

    def __len__(self) -> int:
        return len(self.docs)

    def add(self, doc_id: str, text: str, **payload) -> None:
        tokens = tokenize(text)
        self.docs.append(IndexedDoc(doc_id, text, payload))
        self._tokens.append(tokens)
        self._vectors.append(self.embedder.embed(text))
        for term in set(tokens):
            self._df[term] = self._df.get(term, 0) + 1
        total = sum(len(t) for t in self._tokens)
        self._avgdl = total / len(self._tokens) if self._tokens else 0.0

    def extend(self, docs: Iterable[Tuple[str, str, dict]]) -> None:
        for doc_id, text, payload in docs:
            self.add(doc_id, text, **(payload or {}))

    def _bm25(self, query_tokens: List[str], index: int) -> float:
        tokens = self._tokens[index]
        dl = len(tokens) or 1
        tf: Dict[str, int] = {}
        for term in tokens:
            tf[term] = tf.get(term, 0) + 1
        n = len(self.docs)
        score = 0.0
        for term in query_tokens:
            if term not in tf:
                continue
            df = self._df.get(term, 0)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            freq = tf[term]
            denom = freq + self.k1 * (1 - self.b + self.b * dl / (self._avgdl or 1.0))
            score += idf * (freq * (self.k1 + 1)) / denom
        return score

    def search(self, query: str, limit: int = 8, lexical_weight: float = 0.55) -> List[Tuple[float, IndexedDoc]]:
        if not self.docs:
            return []
        query_tokens = tokenize(query)
        query_vec = self.embedder.embed(query)
        raw_bm25 = [self._bm25(query_tokens, i) for i in range(len(self.docs))]
        max_bm25 = max(raw_bm25) or 1.0
        semantic = [cosine(query_vec, vec) for vec in self._vectors]
        results: List[Tuple[float, IndexedDoc]] = []
        for i, doc in enumerate(self.docs):
            score = lexical_weight * (raw_bm25[i] / max_bm25) + (1 - lexical_weight) * semantic[i]
            if score > 0.001:
                results.append((score, doc))
        results.sort(key=lambda pair: pair[0], reverse=True)
        return results[:limit]


# ── Polish inflection normalisation ────────────────────────────────────────
# A small lexicon of common Polish question words mapped to the vocabulary in
# which memories are usually written. Without this, "w jakim języku" shares no
# tokens with "preferuje odpowiedzi po polsku".
_QUERY_SYNONYMS = {
    "języku": "polsku odpowiedzi język",
    "język": "polsku odpowiedzi język",
    "odpowiadać": "odpowiedzi polsku",
    "baza": "postgres postgresql sqlite danych",
    "bazy": "postgres postgresql sqlite danych",
    "danych": "baza postgres postgresql",
    "sekrety": "klucz hasło password token 1password",
    "sekret": "klucz hasło password token",
    "hasła": "klucz password hasło",
    "kiedy": "poniedziałek wtorek środa czwartek piątek godzina termin",
    "co": "",
    "gdzie": "w trzymamy",
    "jak": "",
    "dlaczego": "",
}


def expand_query(text: str) -> str:
    """Append synonym hints for Polish interrogatives before embedding."""
    hints: List[str] = []
    for word in _TOKEN_RE.findall((text or "").lower()):
        hint = _QUERY_SYNONYMS.get(word)
        if hint:
            hints.append(hint)
    return (text or "") + (" " + " ".join(hints) if hints else "")
