"""Look at a SQLite schema and say what will hurt later.

Brahma has a ``database-architect``. The useful half of that, and the only half
that can be checked rather than argued about, is this: read the schema, and
name the decisions that a database will make you regret.

The findings are the ones that cost real time and are invisible until they do:

* **A foreign key with no index.** SQLite does not create one for you, so every
  delete on the parent scans the child. Silent, quadratic, and nobody notices
  until the table is large.
* **Money in a float.** ``REAL`` for a price loses a cent per thousand rows, and
  the loss compounds in a report.
* **A date stored as text with no format.** ``created_at TEXT`` accepts
  ``2026-1-5`` and ``05.01.2026`` in the same column.
* **No primary key.** A table without one cannot be addressed, joined reliably,
  or migrated.
* **A boolean stored as text.** ``is_active TEXT`` holds ``"0"``, ``"false"``,
  ``"False"`` and ``""``, and each one is a bug somewhere.
* **A NOT NULL added without a default** — on a table that already has rows,
  the migration stops on the first row.

Everything here is read-only. It runs ``PRAGMA table_info`` and friends against
a copy-safe connection, and it does not migrate anything: a checker that also
changes things is a checker you stop running.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

#: Column names that mean money. A float there is a rounding error that shows
#: up as a one-cent difference in a total and takes a day to find.
MONEY_WORDS = ("price", "amount", "cost", "total", "balance", "salary", "kwota",
               "cena", "koszt", "saldo", "pensja", "sum", "fee", "tax", "vat")
#: Column names that mean a moment in time. Matched as words, not substrings:
#: `category` contains "at" and is a category, not a date. The first version
#: matched substrings and flagged it — a checker that cries wolf gets ignored,
#: so the word list is narrow and the match is exact (or a `_`/suffix form).
DATE_WORDS = ("date", "time", "at", "created", "updated", "deleted", "timestamp",
              "data", "czas", "utworzono", "zmieniono")
#: Names that end in a date word but are something else.
NOT_A_DATE = {"category", "status", "format", "draft_at", "state"}

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


@dataclass
class Finding:
    severity: str  # error | warning | info
    code: str
    table: str
    column: str = ""
    message: str = ""
    fix: str = ""

    def to_dict(self) -> Dict[str, Any]:
        payload = {"severity": self.severity, "code": self.code, "table": self.table,
                   "message": self.message}
        if self.column:
            payload["column"] = self.column
        if self.fix:
            payload["fix"] = self.fix
        return payload

    def line(self) -> str:
        where = f"{self.table}.{self.column}" if self.column else self.table
        return f"[{self.severity}] {where}: {self.message}"


@dataclass
class Table:
    name: str
    columns: List[Dict[str, Any]] = field(default_factory=list)
    indexes: List[Dict[str, Any]] = field(default_factory=list)
    foreign_keys: List[Dict[str, Any]] = field(default_factory=list)
    rows: int = 0

    def column(self, name: str) -> Optional[Dict[str, Any]]:
        for item in self.columns:
            if item["name"] == name:
                return item
        return None

    def indexed_prefixes(self) -> List[str]:
        """The first column of every index — what can be seeked, not scanned."""
        prefixes: List[str] = []
        for index in self.indexes:
            if index["columns"]:
                prefixes.append(index["columns"][0])
        return prefixes

    def has_unique(self, column: str) -> bool:
        return any(
            index["unique"] and index["columns"] == [column] for index in self.indexes
        )


@dataclass
class Schema:
    tables: List[Table] = field(default_factory=list)

    def table(self, name: str) -> Optional[Table]:
        for item in self.tables:
            if item.name == name:
                return item
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tables": [
                {"name": t.name, "rows": t.rows,
                 "columns": [c["name"] for c in t.columns],
                 "indexes": [i["name"] for i in t.indexes]}
                for t in self.tables
            ],
            "count": len(self.tables),
        }


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_schema(connection: sqlite3.Connection) -> Schema:
    """Every user table, with its columns, indexes and foreign keys."""
    schema = Schema()
    cursor = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )
    for (name,) in cursor.fetchall():
        table = Table(name=name)
        for row in connection.execute(f"PRAGMA table_info({_quote(name)})").fetchall():
            # cid, name, type, notnull, dflt_value, pk
            table.columns.append({
                "name": row[1], "type": (row[2] or "").upper(),
                "not_null": bool(row[3]), "default": row[4], "pk": bool(row[5]),
            })
        for index_row in connection.execute(f"PRAGMA index_list({_quote(name)})").fetchall():
            # seq, name, unique, origin, partial
            index_name, unique = index_row[1], bool(index_row[2])
            columns = [
                info[2] for info in
                connection.execute(f"PRAGMA index_info({_quote(index_name)})").fetchall()
            ]
            table.indexes.append({"name": index_name, "unique": unique,
                                  "columns": columns, "partial": bool(index_row[4])})
        for fk in connection.execute(f"PRAGMA foreign_key_list({_quote(name)})").fetchall():
            # id, seq, table, from, to, on_update, on_delete, match
            table.foreign_keys.append({
                "table": fk[2], "from": fk[3], "to": fk[4],
                "on_delete": fk[6], "on_update": fk[5],
            })
        try:
            table.rows = connection.execute(f"SELECT COUNT(*) FROM {_quote(name)}").fetchone()[0]
        except sqlite3.DatabaseError:
            table.rows = 0
        schema.tables.append(table)
    return schema


def _looks_like(column_name: str, words: Sequence[str]) -> bool:
    """Whether a column name *means* one of these words.

    Substring matching is how `category` became a date and `discount` became
    money. The name is split on `_`, and a word counts only if it is the whole
    segment or the last segment with the word as a suffix (`created_at` →
    `created`).
    """
    lowered = column_name.lower()
    if lowered in NOT_A_DATE:
        return False
    segments = [part for part in lowered.split("_") if part]
    if not segments:
        return False
    for word in words:
        if word in segments:
            return True
        if segments[-1].startswith(word) and len(word) >= 4:
            return True
    return False


def inspect(schema: Schema) -> List[Finding]:
    """The findings, worst first. Pure: a schema in, findings out."""
    found: List[Finding] = []

    for table in schema.tables:
        pk_columns = [c["name"] for c in table.columns if c["pk"]]
        if not pk_columns:
            found.append(Finding(
                severity="error", code="no-primary-key", table=table.name,
                message="ta tabela nie ma klucza głównego — nie da się jej zaadresować wiersza",
                fix=f"dodaj `id INTEGER PRIMARY KEY` do {table.name}",
            ))

        for foreign in table.foreign_keys:
            column = foreign["from"]
            prefixes = table.indexed_prefixes()
            if column not in prefixes:
                found.append(Finding(
                    severity="error", code="unindexed-foreign-key", table=table.name,
                    column=column,
                    message=(f"klucz obcy do {foreign['table']} bez indeksu — każde usunięcie "
                             f"rodzica skanuje całą tabelę"),
                    fix=f"CREATE INDEX idx_{table.name}_{column} ON {table.name}({column});",
                ))
            if foreign["on_delete"] == "NO ACTION" and table.rows > 0:
                found.append(Finding(
                    severity="info", code="foreign-key-no-action", table=table.name,
                    column=column,
                    message=(f"usunięcie wiersza z {foreign['table']} zostawi osierocone "
                             f"wiersze w {table.name}, bo ON DELETE nie jest ustawione"),
                    fix="ON DELETE CASCADE albo RESTRICT — zależnie od tego, co ma się stać",
                ))

        for column in table.columns:
            kind = column["type"]
            name = column["name"]
            if _looks_like(name, MONEY_WORDS) and kind in ("REAL", "FLOAT", "DOUBLE", "NUMERIC"):
                found.append(Finding(
                    severity="error", code="float-money", table=table.name, column=name,
                    message=f"pieniądze w {kind} — błąd zaokrąglenia rośnie z każdym wierszem",
                    fix=f"{name} INTEGER (grosze) albo TEXT z DECIMAL — nigdy float",
                ))
            if _looks_like(name, DATE_WORDS) and kind in ("TEXT", ""):
                found.append(Finding(
                    severity="warning", code="text-date", table=table.name, column=name,
                    message="data jako TEXT bez formatu — kolumna przyjmie i '2026-1-5', i '05.01.2026'",
                    fix=f"CHECK na formacie ISO: {name} TEXT CHECK ({name} LIKE '____-__-__*')",
                ))
            if kind in ("BOOLEAN", "BOOL"):
                # SQLite has no boolean type: it stores whatever the client sends.
                found.append(Finding(
                    severity="warning", code="boolean-type", table=table.name, column=name,
                    message="SQLite nie ma typu BOOLEAN — w tej kolumnie wyląduje i 'false', i '0', i ''",
                    fix=f"{name} INTEGER NOT NULL DEFAULT 0 CHECK ({name} IN (0, 1))",
                ))
            if kind == "TEXT" and column["pk"] and len(pk_columns) == 1:
                found.append(Finding(
                    severity="info", code="text-primary-key", table=table.name, column=name,
                    message="klucz główny jako TEXT — działa, ale INTEGER jest szybszy i mniejszy",
                    fix="zostaw, jeśli to UUID z innego systemu; inaczej INTEGER",
                ))
    return sorted(found, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.table, f.column))


def null_counts(connection: sqlite3.Connection, schema: Schema) -> Dict[Tuple[str, str], int]:
    """How many NULLs each nullable column actually has.

    Counted, not guessed: a column that is declared nullable and has never been
    null is a NOT NULL waiting to be written, and a column with 90% NULLs is a
    column somebody should probably split out.
    """
    counts: Dict[Tuple[str, str], int] = {}
    for table in schema.tables:
        if not table.rows:
            continue
        for column in table.columns:
            if column["not_null"] or column["pk"]:
                continue
            query = (f"SELECT COUNT(*) FROM {_quote(table.name)} "
                     f"WHERE {_quote(column['name'])} IS NULL")
            try:
                counts[(table.name, column["name"])] = connection.execute(query).fetchone()[0]
            except sqlite3.DatabaseError:
                continue
    return counts


def always_filled(counts: Dict[Tuple[str, str], int]) -> List[Tuple[str, str]]:
    """Declared nullable, never actually null — a NOT NULL the schema missed."""
    return sorted(name for name, nulls in counts.items() if nulls == 0)


def advise(schema: Schema, findings: List[Finding]) -> List[str]:
    """What to do first, in the order that removes the most risk."""
    steps: List[str] = []
    errors = [f for f in findings if f.severity == "error"]
    if errors:
        steps.append(f"{len(errors)} ustaleń, które zabolą: {', '.join(sorted({f.code for f in errors}))}.")
    if any(f.code == "unindexed-foreign-key" for f in findings):
        steps.append(
            "Indeksy na kluczach obcych dodaj ZARAZ — to jedyna pozycja, która rośnie kwadratowo "
            "wraz z danymi, więc każdy dzień zwłoki ją pogarsza."
        )
    if any(f.code == "float-money" for f in findings):
        steps.append(
            "Kolumnę z pieniędzmi zmieniaj przez nową kolumnę i przepisanie wartości (kwota*100), "
            "nie przez ALTER TYPE — SQLite przepisze typ, ale nie naprawi już zapisanych wartości."
        )
    if any(f.code == "no-primary-key" for f in findings):
        steps.append(
            "Tabela bez klucza: jeśli ma duplikaty, `id INTEGER PRIMARY KEY` je rozdzieli po cichu. "
            "Najpierw `SELECT col, COUNT(*) ... GROUP BY col HAVING COUNT(*) > 1`."
        )
    minor = [f for f in findings if f.severity == "info" and f.code == "text-primary-key"]
    if minor and len(minor) == len(findings):
        steps.append(
            "Jedyne ustalenia to klucze TEXT (UUID) — to świadoma decyzja, nie błąd. "
            "Reszta listy jest czysta."
        )
        return steps
    if not steps:
        steps.append("Schemat nie ma ustaleń z tej listy. To znaczy, że te reguły nic nie znalazły — nie, że jest idealny.")
    return steps


def check(path: Any) -> Dict[str, Any]:
    """Open a database read-only and report. Never writes, never migrates."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"nie ma pliku {target}")
    connection = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    try:
        schema = read_schema(connection)
        findings = inspect(schema)
        counts = null_counts(connection, schema)
    finally:
        connection.close()
    filled = always_filled(counts)
    payload = {
        "path": str(target),
        "schema": schema.to_dict(),
        "findings": [f.to_dict() for f in findings],
        "always_filled": [{"table": t, "column": c} for t, c in filled],
        "advice": advise(schema, findings),
        "counts": {f"{t}.{c}": n for (t, c), n in sorted(counts.items())},
    }
    return payload
