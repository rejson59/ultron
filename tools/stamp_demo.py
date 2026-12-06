"""The demo on the landing page, generated from the rules that actually run.

A landing page that says "it understands natural language" is a claim. A page
that shows a box where you type "jaka pogoda w Krakowie" and answers *which
skill that sentence would call, and with what arguments* is evidence — and it is
evidence about the real program, because the table below is produced by running
the real router, not by typing it out.

Two things this deliberately does not do:

* It does not call a model. The rules answer without one, which is exactly the
  point being made: no key, no network, no model, and still the right skill.
* It does not fake a forecast. The answer shown is what Ultron decided to do,
  not what it would have said; inventing a temperature in a demo would undercut
  the honesty the weather skill is built around.

The examples are chosen to show the interesting part rather than the easy one:
a sentence that is a calendar event, a sentence that must *not* become one
("zaplanuj wakacje" has no time), and a question that routes to a search rather
than to a file.

    python tools/stamp_demo.py site/index.html
"""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

MARKER_START = "<!-- DEMO:BEGIN -->"
MARKER_END = "<!-- DEMO:END -->"

#: The examples, with the reason each one is interesting. Written out because a
#: machine cannot pick a *good* example — only a representative one.
EXAMPLES: List[Dict[str, str]] = [
    {
        "text": "jaka pogoda w Krakowie",
        "en": "No key, no sign-up. The city is read from the sentence.",
        "pl": "Bez klucza i bez konta. Miasto odczytane ze zdania.",
    },
    {
        "text": "zaplanuj dentysta jutro 15:00",
        "en": "A calendar entry: the title is \"dentysta\", the time is tomorrow at 15:00.",
        "pl": "Wpis do kalendarza: tytuł „dentysta”, czas — jutro o 15:00.",
    },
    {
        "text": "zaplanuj wakacje",
        "en": "No time means no event — this one goes to the model as a conversation.",
        "pl": "Brak czasu to brak wydarzenia — to zdanie idzie do modelu jako rozmowa.",
    },
    {
        "text": "kto to był Kopernik",
        "en": "A factual question: Wikipedia, with the source URL on the answer.",
        "pl": "Pytanie o fakt: Wikipedia, z adresem źródła przy odpowiedzi.",
    },
    {
        "text": "znajdź plik raport.txt",
        "en": "The same verb, a different target: a file is a file, not a search.",
        "pl": "Ten sam czasownik, inny cel: plik to plik, nie wyszukiwanie.",
    },
]

#: What the page says when the router declines. It must not look like a failure:
#: falling through to the model is the designed behaviour for a conversation.
DECLINED = {
    "skill": "(the model)",
    "en": "No rule matched, so this is a conversation — it goes to the model, which is what you pay for the open-ended part.",
    "pl": "Żadna reguła nie pasuje, więc to rozmowa — trafia do modelu, i za to właśnie płacisz w części otwartej.",
}


def _payload() -> Dict[str, Any]:
    """Run the real router over the examples and record what it decided."""
    from ultron.router import route

    items = []
    for example in EXAMPLES:
        hit = route(example["text"])
        items.append(
            {
                "text": example["text"],
                "en": example["en"],
                "pl": example["pl"],
                "skill": hit.skill if hit else DECLINED["skill"],
                "args": hit.args if hit else {},
                "rule": hit.rule if hit else DECLINED["en"],
            }
        )
    return {"examples": items}


def render(payload: Dict[str, Any]) -> str:
    """The section body, inline — no fetch, because the page must work offline."""
    rows = []
    for item in payload["examples"]:
        args = json.dumps(item["args"], ensure_ascii=False, sort_keys=True)
        if len(args) > 110:
            args = args[:107] + "…"
        rows.append(
            '      <button class="demo-run" type="button"'
            f' data-text="{html.escape(item["text"], quote=True)}"'
            f' data-skill="{html.escape(item["skill"])}"'
            f' data-args="{html.escape(args, quote=True)}"'
            f' data-en="{html.escape(item["en"], quote=True)}"'
            f' data-pl="{html.escape(item["pl"], quote=True)}">'
            f'<code>{html.escape(item["text"])}</code></button>'
        )
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True).replace("</", "<\\/")
    return (
        f"{MARKER_START}\n"
        '    <script type="application/json" id="demo-data">' + payload_json + "</script>\n"
        '    <div class="demo reveal">\n'
        '      <div class="demo-input">\n'
        '        <input id="demo-ask" type="text" autocomplete="off" spellcheck="false"\n'
        '               aria-label="Type a request"\n'
        '               data-en-ph="Type anything — e.g. jaka pogoda w Krakowie"\n'
        '               data-pl-ph="Napisz cokolwiek — np. jaka pogoda w Krakowie">\n'
        '        <button id="demo-go" type="button" data-en="Decide" data-pl="Zdecyduj">Decide</button>\n'
        "      </div>\n"
        '      <div class="demo-out" id="demo-out" aria-live="polite"></div>\n'
        '      <p class="demo-try" data-en="Or try one of these:" data-pl="Albo spróbuj jednego z tych:">Or try one of these:</p>\n'
        '      <div class="demo-examples">\n' + "\n".join(rows) + "\n      </div>\n"
        '      <p class="demo-foot" data-en="The decision above comes from the same rules that run in the app — no model, no network. '
        'What the skill would then answer (a forecast, a search result) is not shown, because inventing one here would be the same lie the weather skill refuses." '
        'data-pl="Decyzja powyżej pochodzi z tych samych reguł, które działają w programie — bez modelu, bez sieci. '
        'To, co umiejętność odpowiedziałaby dalej (prognoza, wynik wyszukiwania), nie jest pokazane, bo wymyślenie tego tutaj byłoby tym samym kłamstwem, którego odmawia umiejętność pogody.">'
        "The decision above comes from the same rules that run in the app — no model, no network. "
        "What the skill would then answer (a forecast, a search result) is not shown, because inventing one here would be the same lie the weather skill refuses.</p>\n"
        "    </div>\n"
        f"{MARKER_END}"
    )


def stamp(page: Path) -> bool:
    text = page.read_text(encoding="utf-8")
    if MARKER_START not in text or MARKER_END not in text:
        raise SystemExit(f"{page} has no {MARKER_START} … {MARKER_END} block to fill")
    head, rest = text.split(MARKER_START, 1)
    _, tail = rest.split(MARKER_END, 1)
    payload = _payload()
    page.write_text(head + render(payload) + tail, encoding="utf-8")
    return True


def main(argv: List[str]) -> int:
    targets = [Path(a) for a in argv[1:]] or [Path("site/index.html")]
    for target in targets:
        if not target.is_file():
            print(f"no such file: {target}", file=sys.stderr)
            return 2
        stamp(target)
        print(f"demo stamped into {target}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
