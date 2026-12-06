"""Search the web without an API key, and without pretending the answer is a fact.

Brahma calls a paid search API and hands the model a list of links. This module
takes a different position: most questions a desktop assistant is asked out loud
have a *referenced* answer already — an encyclopedia entry with a revision
history — and the honest way to use it is to quote it and say where it came
from.

Two sources, both key-free:

* **Wikipedia** (the user's language first, English as a fallback) for the
  definition-shaped question: "what is photosynthesis", "who was Copernicus".
* **Wikidata** for the fact-shaped one: "when was X born", "what is the capital
  of Y". These are triples with references, not prose an LLM made up.

What it refuses to do: scrape Google (that breaks on the first sign-in wall and
is against their terms), or present a search *snippet* as a verified answer. If
neither source has anything, it returns ``ok: False`` saying so — a confident
wrong answer is the one failure mode that makes an assistant useless, because
you stop checking it.

Every answer carries ``source`` and ``url``, so the reader can go and disagree.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

WIKI_API = "https://{lang}.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"

USER_AGENT = "ultron-search/1.0 (+local desktop assistant; contact: repository owner)"

#: Wikidata properties worth knowing by name. A raw P569 in an answer is noise.
PROPERTIES = {
    "P569": "data urodzenia",
    "P570": "data śmierci",
    "P36": "stolica",
    "P1082": "populacja",
    "P17": "kraj",
    "P19": "miejsce urodzenia",
    "P39": "stanowisko",
    "P571": "data założenia",
    "P50": "autor",
    "P31": "typ",
}

MAX_EXTRACT_CHARS = 1200


class SearchError(RuntimeError):
    """A sentence about why there is no answer, meant to be shown as-is."""


def _get_json(url: str, *, timeout: float = 12.0) -> Dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        if exc.code == 404:
            raise SearchError("źródło nie zna tego tematu (404).") from exc
        raise SearchError(f"wyszukiwanie odpowiedziało błędem {exc.code}.") from exc
    except urllib.error.URLError as exc:  # type: ignore[attr-defined]
        raise SearchError("brak sieci — nie mogę sprawdzić, więc nie odpowiadam z pamięci.") from exc
    except (TimeoutError, ValueError, OSError) as exc:
        raise SearchError(f"nie udało się odczytać odpowiedzi wyszukiwania ({type(exc).__name__}).") from exc


# ── wikipedia ─────────────────────────────────────────────────────────
def wikipedia(query: str, *, language: str = "pl", sentences: int = 3, timeout: float = 12.0) -> Dict[str, Any]:
    """The opening sentences of the best-matching article, with its URL.

    ``sentences`` is passed to the API, not sliced afterwards: asking for three
    sentences and cutting the string at a period gets you "ok. 1900." and half
    an abbreviation, which reads like a corrupted document.
    """
    query = (query or "").strip()
    if not query:
        raise SearchError("puste pytanie — nie ma czego szukać.")

    attempts: List[str] = [language]
    if language != "en":
        attempts.append("en")

    last_error: Optional[SearchError] = None
    for lang in attempts:
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": query,
            "gsrlimit": 1,
            "prop": "extracts|info",
            "exintro": 1,
            "explaintext": 1,
            "exsentences": max(1, min(int(sentences or 3), 8)),
            "inprop": "url",
            "redirects": 1,
        }
        try:
            payload = _get_json(f"{WIKI_API.format(lang=lang)}?{urllib.parse.urlencode(params)}", timeout=timeout)
        except SearchError as exc:
            last_error = exc
            continue
        pages = ((payload.get("query") or {}).get("pages") or {})
        if not pages:
            continue
        page = next(iter(pages.values()))
        extract = (page.get("extract") or "").strip()
        if not extract:
            continue
        return {
            "ok": True,
            "title": page.get("title") or query,
            "extract": extract,
            "url": page.get("fullurl") or f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(page.get('title', query))}",
            "language": lang,
            "source": f"Wikipedia ({lang})",
            "kind": "encyclopedia",
        }
    if last_error:
        raise last_error
    raise SearchError(f"Wikipedia nie ma artykułu na temat „{query}”. Spróbuj inaczej to nazwać.")


# ── wikidata ──────────────────────────────────────────────────────────
def _entity_label(claims: Dict[str, Any], lang: str) -> Optional[str]:
    labels = claims.get("labels") or {}
    for key in (lang, "en"):
        if key in labels:
            return labels[key].get("value")
    return None


def wikidata(query: str, *, language: str = "pl", timeout: float = 12.0) -> Dict[str, Any]:
    """Facts as triples from Wikidata, with the item's own URL.

    Only properties in :data:`PROPERTIES` are reported; a dump of 400 statements
    is not an answer, and the ones left out are the ones a person never asks
    about out loud.
    """
    query = (query or "").strip()
    if not query:
        raise SearchError("puste pytanie — nie ma czego szukać.")

    params = {"action": "wbsearchentities", "format": "json", "search": query, "language": language, "limit": 1}
    payload = _get_json(f"{WIKIDATA_API}?{urllib.parse.urlencode(params)}", timeout=timeout)
    hits = payload.get("search") or []
    if not hits:
        raise SearchError(f"Wikidata nie zna „{query}”.")

    hit = hits[0]
    entity_id = hit.get("id")
    entity_payload = _get_json(f"https://www.wikidata.org/wiki/Special:EntityData/{entity_id}.json", timeout=timeout)
    entity = ((entity_payload.get("entities") or {}).get(entity_id) or {})
    label = _entity_label(entity, language) or hit.get("label") or query

    facts: List[Dict[str, str]] = []
    for prop, name in PROPERTIES.items():
        claim = (entity.get("claims") or {}).get(prop) or []
        if not claim:
            continue
        value = claim[0].get("mainsnak", {}).get("datavalue", {}).get("value")
        if value is None:
            continue
        if isinstance(value, dict) and "time" in value:
            value = str(value["time"]).lstrip("+").split("T")[0]
        elif isinstance(value, dict) and "amount" in value:
            value = str(value["amount"]).lstrip("+")
        elif isinstance(value, dict) and "id" in value:
            value = value["id"]
        facts.append({"property": name, "value": str(value)})

    description = None
    for key in (language, "en"):
        descriptions = entity.get("descriptions") or {}
        if key in descriptions:
            description = descriptions[key].get("value")
            break

    return {
        "ok": True,
        "title": label,
        "description": description,
        "facts": facts,
        "url": f"https://www.wikidata.org/wiki/{entity_id}",
        "source": "Wikidata",
        "kind": "facts",
    }


def search(query: str, *, language: str = "pl", mode: str = "auto", timeout: float = 12.0) -> Dict[str, Any]:
    """Answer from the best source for the shape of the question.

    ``mode`` is ``"auto"``, ``"wiki"`` or ``"facts"``. Auto prefers Wikidata
    when the query looks like a fact question ("kiedy urodził się", "stolica"),
    because a story about someone is not as useful as their date of birth when
    the date of birth is what was asked for.
    """
    lowered = (query or "").lower()
    if mode == "auto":
        fact_words = ("kiedy", "urodz", "zmar", "stolic", "ile lud", "populac", "when was", "born", "capital", "died")
        mode = "facts" if any(word in lowered for word in fact_words) else "wiki"

    if mode == "facts":
        try:
            return wikidata(query, language=language, timeout=timeout)
        except SearchError:
            # Fall back rather than fail: a prose answer beats no answer, once
            # the source still ends up on screen.
            return wikipedia(query, language=language, timeout=timeout)
    try:
        return wikipedia(query, language=language, timeout=timeout)
    except SearchError:
        return wikidata(query, language=language, timeout=timeout)


def answer_text(result: Dict[str, Any], *, language: str = "pl") -> str:
    """The result as a short citation-bearing reply."""
    if not result.get("ok"):
        return result.get("error") or "nie znalazłem odpowiedzi"
    if result.get("kind") == "facts":
        head = f"{result['title']}"
        if result.get("description"):
            head += f" — {result['description']}"
        facts = result.get("facts") or []
        if not facts:
            return f"{head}. ({result['source']}, {result['url']})"
        lines = [f"• {fact['property']}: {fact['value']}" for fact in facts]
        return head + "\n" + "\n".join(lines) + f"\n({result['source']}, {result['url']})"
    return f"{result['extract']}\n({result['source']}, {result['url']})"
