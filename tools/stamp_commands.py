"""The CLI reference table, generated from the parser instead of typed.

The page had a "command book" of eighteen hand-picked commands and the CLI had
thirty-eight subcommands. The eighteen were real — the test that runs each one
proved that — but a reader could not discover the other twenty, and the page
never said it was a selection.

A hand-written table of everything would drift the moment a command is added,
the same way the tool table did. So this generates the full reference from the
parser, writes it between markers in index.html, and a test fails when the
checked-in copy no longer matches what the parser says. The page cannot claim
a command that does not exist, and cannot fall behind one that does.

    python tools/stamp_commands.py            # show what would change
    python tools/stamp_commands.py --write    # update index.html
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "site" / "index.html"

BEGIN = "<!-- BEGIN GENERATED COMMANDS -->"
END = "<!-- END GENERATED COMMANDS -->"

#: The heading above the table states a count in words. It was hand-written
#: ("All thirty-eight") and went stale the moment a command was added, which is
#: the same drift the table itself was generated to stop. Both are stamped now.
NUMBER_WORDS = {
    30: ("thirty", "trzydzieści"),
    31: ("thirty-one", "trzydzieści jeden"),
    32: ("thirty-two", "trzydzieści dwa"),
    33: ("thirty-three", "trzydzieści trzy"),
    34: ("thirty-four", "trzydzieści cztery"),
    35: ("thirty-five", "trzydzieści pięć"),
    36: ("thirty-six", "trzydzieści sześć"),
    37: ("thirty-seven", "trzydzieści siedem"),
    38: ("thirty-eight", "trzydzieści osiem"),
    39: ("thirty-nine", "trzydzieści dziewięć"),
    40: ("forty", "czterdzieści"),
    41: ("forty-one", "czterdzieści jeden"),
    42: ("forty-two", "czterdzieści dwa"),
    43: ("forty-three", "czterdzieści trzy"),
    44: ("forty-four", "czterdzieści cztery"),
    45: ("forty-five", "czterdzieści pięć"),
}

BEGIN_HEADING = "<!-- BEGIN GENERATED HEADING -->"
END_HEADING = "<!-- END GENERATED HEADING -->"

#: One line per command in the page's own words. The parser's `help` strings
#: are terse ("tail the audit trail"); these say what the command is *for*,
#: which is what a reader deciding whether to run it needs. A command with no
#: entry here still appears — with the parser's own help — because a missing
#: entry must not mean a missing command.
PLAIN: dict[str, Tuple[str, str]] = {
    "attention": ("What it would say unprompted, and why it is quiet",
                  "Co powiedziałby sam z siebie i dlaczego milczy"),
    "audit": ("Every action it took, newest last",
              "Każda podjęta akcja, najnowsza na końcu"),
    "brain": ("Which local model answers, and how to get one",
              "Który lokalny model odpowiada i skąd go wziąć"),
    "brightness": ("Read or set the screen brightness",
                   "Odczytaj lub ustaw jasność ekranu"),
    "chat": ("Talk to it. One message, or an interactive session",
             "Rozmawiaj. Jedna wiadomość albo sesja interaktywna"),
    "clipboard": ("What you copied, classified — keeps a notice, never the text",
                  "Co skopiowałeś, rozpoznane — trzyma notkę, nigdy treść"),
    "crucible": ("Prove a skill in a sandbox before trusting it",
                 "Udowodnij umiejętność w piaskownicy, zanim jej zaufasz"),
    "desk": ("Save the open apps and tabs; restoring prints a plan first",
             "Zapisz otwarte aplikacje i karty; przywracanie najpierw wypisuje plan"),
    "doctor": ("Every check with a verdict. The first thing to run when something is wrong",
               "Każde sprawdzenie z wyrokiem. Pierwsza rzecz do uruchomienia, gdy coś nie gra"),
    "document": ("Text out of a PDF, Word file, spreadsheet or deck — with notes on what was unreadable",
                 "Tekst z PDF-a, Worda, arkusza albo prezentacji — z notką, czego nie dało się odczytać"),
    "forge": ("Write a skill, prove it, hot-load it. Keep it or drop it",
              "Napisz umiejętność, dowiedź jej, załaduj na gorąco. Zatrzymaj albo odrzuć"),
    "gui": ("The desktop window, with the status of what it is doing",
            "Okno desktopowe ze stanem tego, co robi"),
    "heal": ("Paste a traceback. It finds the frame in its own code, patches, tests, rolls back on red",
             "Wklej traceback. Znajdzie ramkę we własnym kodzie, poprawi, przetestuje, wycofa przy czerwonym"),
    "init": ("First run: permissions once, in plain language, then a health check",
             "Pierwsze uruchomienie: zgody raz, po ludzku, potem sprawdzenie maszyny"),
    "install": ("Add it to the OS application list",
                "Dodaj do listy aplikacji systemu"),
    "mcp": ("Add servers it can call — files, git, sqlite, browser, search",
            "Dodaj serwery, które może wołać — pliki, git, sqlite, przeglądarka, wyszukiwanie"),
    "memory": ("Free memory, and measure whether it actually helped",
               "Zwolnij pamięć i zmierz, czy to faktycznie pomogło"),
    "mute": ("Toggle mute", "Przełącz wyciszenie"),
    "network": ("Who is on the network, with vendors. Nothing is scanned without --probe",
                "Kto jest w sieci, z producentami. Nic nie skanowane bez --probe"),
    "pair": ("Pair this machine with a phone or another computer",
             "Sparuj tę maszynę z telefonem albo innym komputerem"),
    "patches": ("What the healer changed, and undo it",
                "Co healer zmienił, i cofnij to"),
    "patterns": ("What it noticed about your own habits",
                 "Co zauważył w twoich nawykach"),
    "permissions": ("What it is allowed to touch, and how to change that",
                    "Czego może dotykać i jak to zmienić"),
    "rea": ("Reverse-engineer an app with evidence (via the REA MCP server)",
            "Zreversuj aplikację z dowodami (przez serwer REA MCP)"),
    "reinstall": ("Delete every previous Ultron, then install this build cleanly",
                  "Usuń każdą poprzednią wersję i zainstaluj ten build od nowa"),
    "routes": ("What is answered locally, without a model",
               "Co jest odpowiadane lokalnie, bez modelu"),
    "routine": ("Scheduled habits that run on their own", "Zaplanowane nawyki, które działają same"),
    "see": ("Look at the screen and answer a question about it",
            "Spójrz na ekran i odpowiedz na pytanie o niego"),
    "serve": ("The local HTTP/WebSocket API and the phone PWA",
              "Lokalne API HTTP/WebSocket i PWA na telefon"),
    "setup": ("Move this build into a folder and add a Start Menu entry",
              "Przenieś build do folderu i dodaj wpis w menu Start"),
    "skills": ("List, inspect or remove skills",
               "Wylistuj, obejrzyj albo usuń umiejętności"),
    "space": ("What is filling the disk, folder by folder. Read-only — no --delete exists",
              "Co zajmuje dysk, folder po folderze. Tylko odczyt — flaga --delete nie istnieje"),
    "speak": ("Synthesize speech from text", "Zamień tekst na mowę"),
    "system": ("Machine snapshot, processes, network",
               "Zrzut maszyny, procesy, sieć"),
    "uninstall": ("Remove shortcuts and files; your data stays",
                  "Usuń skróty i pliki; twoje dane zostają"),
    "update": ("Check for, or install, a newer release",
               "Sprawdź, czy jest nowsze wydanie, albo je zainstaluj"),
    "volume": ("Read or set the output volume", "Odczytaj lub ustaw głośność"),
    "watch": ("Report screen changes as they happen",
              "Raportuj zmiany ekranu, gdy się dzieją"),
    "whoami": ("What it knows about you — and what it has promised not to guess",
               "Co o tobie wie — i czego obiecał nie zgadywać"),
}


#: Hidden plumbing the page must not list: `probe-tk` is a Tk self-check that
#: `doctor` runs in a child process. The reference shows what a user can type.
INTERNAL_COMMANDS = {"probe-tk"}


def commands() -> List[Tuple[str, str, str]]:
    """(name, english, polish) for every public subcommand, sorted by name."""
    from ultron import cli

    parser = cli.build_parser()
    found: dict[str, str] = {}
    for action in parser._subparsers._group_actions:  # type: ignore[attr-defined]
        for choice in action._choices_actions:  # type: ignore[attr-defined]
            found[choice.dest] = (choice.help or "").strip()

    rows: List[Tuple[str, str, str]] = []
    for name in sorted(found):
        if name in INTERNAL_COMMANDS:
            continue
        english, polish = PLAIN.get(name, (found[name] or "—", found[name] or "—"))
        rows.append((name, english, polish))
    return rows


def render() -> str:
    rows = commands()
    lines = [
        BEGIN,
        '<div class="ref-table reveal">',
        f'  <p class="ref-count" data-en="{len(rows)} commands, generated from the parser" '
        f'data-pl="{len(rows)} komend, wygenerowane z parsera">'
        f"{len(rows)} commands, generated from the parser</p>",
        '  <div class="ref-rows">',
    ]
    for name, english, polish in rows:
        lines.append(
            f'    <div class="ref-row">'
            f'<code>{html.escape(name)}</code>'
            f'<span data-en="{html.escape(english, quote=True)}" '
            f'data-pl="{html.escape(polish, quote=True)}">{html.escape(english)}</span>'
            f"</div>"
        )
    lines += ["  </div>", "</div>", END]
    return "\n".join(lines)


def render_heading() -> str:
    """The section heading, with both counts taken from the parser."""
    rows = commands()
    english, polish = NUMBER_WORDS.get(
        len(rows), (f"{len(rows)}", f"{len(rows)}")
    )
    return (
        BEGIN_HEADING + "\n"
        "        <h2 data-html=\"1\"\n"
        f'            data-en="Every command, worth knowing. <em>All {english}, generated from the parser.</em>"\n'
        f'            data-pl="Każda komenda warta poznania. <em>Wszystkie {polish}, wygenerowane z parsera.</em>">'
        f"Every command, worth knowing. <em>All {english}, generated from the parser.</em></h2>\n"
        + END_HEADING
    )


def write(target: Path = INDEX) -> bool:
    """Replace the generated block. Returns True when the file changed."""
    text = target.read_text(encoding="utf-8")
    block = render()
    pattern = re.compile(
        re.escape(BEGIN) + r".*?" + re.escape(END), re.DOTALL
    )
    if pattern.search(text):
        updated = pattern.sub(lambda _: block, text)
    else:  # first run: insert before the roadmap section
        marker = '<!-- ── roadmap'
        if marker not in text:
            raise SystemExit("cannot find where to insert the reference table")
        updated = text.replace(marker, block + "\n\n" + marker, 1)
    heading_pattern = re.compile(
        re.escape(BEGIN_HEADING) + r".*?" + re.escape(END_HEADING), re.DOTALL
    )
    if heading_pattern.search(updated):
        updated = heading_pattern.sub(lambda _: render_heading(), updated)
    if updated == text:
        return False
    target.write_text(updated, encoding="utf-8")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="update index.html in place")
    args = ap.parse_args()

    if not args.write:
        for name, _english, _polish in commands():
            print(name)
        return 0

    changed = write()
    print("updated" if changed else "already up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
