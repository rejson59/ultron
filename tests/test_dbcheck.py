"""A checker that cries wolf is a checker nobody runs.

Two thirds of this file is about *not* reporting: `category` is not a date,
`discount` is not money, a UUID primary key is a decision and not a defect, and
a healthy schema must produce a clean answer. The rest is about the findings
that do matter — an unindexed foreign key is quadratic, and the bill arrives
when the table is large.
"""

from __future__ import annotations

import sqlite3

import pytest

from ultron import dbcheck


def build(path, script: str):
    connection = sqlite3.connect(path)
    connection.executescript(script)
    connection.commit()
    connection.close()
    return path


BAD = """
CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT NOT NULL);
CREATE TABLE orders (
  customer_id INTEGER REFERENCES customers(id),
  price REAL,
  created_at TEXT,
  is_paid BOOLEAN
);
INSERT INTO customers (email) VALUES ('a@x'), ('b@x');
INSERT INTO orders (customer_id, price, created_at, is_paid) VALUES
  (1, 9.99, '2026-1-5', 'false'), (2, 19.50, '05.01.2026', '0');
"""

GOOD = """
CREATE TABLE customers (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL
);
CREATE TABLE orders (
  id INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  price_cents INTEGER NOT NULL,
  is_paid INTEGER NOT NULL DEFAULT 0 CHECK (is_paid IN (0, 1)),
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_orders_customer_id ON orders(customer_id);
"""


def codes(report) -> set:
    return {f["code"] for f in report["findings"]}


# ── the findings that matter ──────────────────────────────────────────
def test_an_unindexed_foreign_key_is_an_error(tmp_path):
    """SQLite creates no index for a foreign key. Every delete on the parent
    scans the child — silent, quadratic, invisible until the table is large."""
    report = dbcheck.check(build(tmp_path / "a.db", BAD))
    assert "unindexed-foreign-key" in codes(report)
    finding = next(f for f in report["findings"] if f["code"] == "unindexed-foreign-key")
    assert "CREATE INDEX" in finding["fix"]


def test_an_indexed_foreign_key_is_not_reported(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", GOOD))
    assert "unindexed-foreign-key" not in codes(report)


def test_money_in_a_float_is_an_error(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", BAD))
    assert "float-money" in codes(report)


def test_money_in_integer_cents_is_fine(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", GOOD))
    assert "float-money" not in codes(report)


def test_a_table_without_a_primary_key_is_an_error(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", BAD))
    assert "no-primary-key" in codes(report)


def test_a_date_stored_without_a_format_is_a_warning(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", BAD))
    assert "text-date" in codes(report)


def test_a_boolean_column_gets_the_sqlite_specific_warning(tmp_path):
    """SQLite has no boolean: `is_paid BOOLEAN` accepts 'false', '0' and ''."""
    report = dbcheck.check(build(tmp_path / "a.db", BAD))
    assert "boolean-type" in codes(report)


# ── the false alarms this version does not raise ──────────────────────
def test_a_category_is_not_a_date(tmp_path):
    """`category` contains `at`. The first version matched substrings and
    flagged it — on our own memory.db, where it is a rule category."""
    script = """
    CREATE TABLE rules (
      id TEXT PRIMARY KEY,
      rule TEXT NOT NULL UNIQUE,
      category TEXT NOT NULL DEFAULT 'general'
    );
    """
    report = dbcheck.check(build(tmp_path / "a.db", script))
    assert "text-date" not in codes(report)


def test_a_column_that_merely_contains_a_money_word_is_not_money(tmp_path):
    script = "CREATE TABLE t (id INTEGER PRIMARY KEY, discount_note REAL);"
    report = dbcheck.check(build(tmp_path / "a.db", script))
    assert "float-money" not in codes(report)


def test_a_uuid_primary_key_is_reported_as_info_not_as_a_problem(tmp_path):
    script = "CREATE TABLE memories (id TEXT PRIMARY KEY, content TEXT NOT NULL);"
    report = dbcheck.check(build(tmp_path / "a.db", script))
    findings = [f for f in report["findings"] if f["code"] == "text-primary-key"]
    assert findings and findings[0]["severity"] == "info"


def test_a_clean_schema_says_it_is_clean_without_hedging(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", GOOD))
    assert report["findings"] == []
    assert "nic nie znalazły" in " ".join(report["advice"])


def test_our_own_memory_schema_passes(tmp_path, monkeypatch):
    """The first real client of this tool is the project itself. If it finds a
    bug in our own schema, that is a bug — and if it invents one, that is worse.
    """
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    from ultron.memory import Memory

    Memory()
    from ultron.paths import ultron_home

    report = dbcheck.check(ultron_home() / "memory.db")
    problems = [f for f in report["findings"] if f["severity"] in ("error", "warning")]
    assert problems == [], problems


# ── reading the schema ────────────────────────────────────────────────
def test_the_schema_reports_columns_indexes_and_foreign_keys(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", GOOD))
    tables = {t["name"]: t for t in report["schema"]["tables"]}
    assert set(tables) == {"customers", "orders"}
    assert "idx_orders_customer_id" in tables["orders"]["indexes"]


def test_a_column_declared_nullable_but_never_null_is_named(tmp_path):
    """The data knows something the schema does not — and the next row will not.

    `email` is NOT NULL, so it is *not* the example: the point is the nullable
    column that has never actually been null.
    """
    report = dbcheck.check(build(tmp_path / "a.db", BAD))
    filled = {(item["table"], item["column"]) for item in report["always_filled"]}
    assert ("orders", "price") in filled
    assert ("customers", "email") not in filled, "NOT NULL is already honest"


def test_null_counts_are_counted_not_guessed(tmp_path):
    script = """
    CREATE TABLE t (id INTEGER PRIMARY KEY, maybe TEXT, always TEXT);
    INSERT INTO t (maybe, always) VALUES (NULL, 'x'), ('y', 'x');
    """
    report = dbcheck.check(build(tmp_path / "a.db", script))
    assert report["counts"]["t.maybe"] == 1
    assert report["counts"]["t.always"] == 0


def test_checking_a_missing_file_is_an_error_not_an_empty_report(tmp_path):
    with pytest.raises(FileNotFoundError):
        dbcheck.check(tmp_path / "nope.db")


def test_checking_never_writes_to_the_database(tmp_path):
    """A checker that also changes things is a checker you stop running."""
    path = build(tmp_path / "a.db", BAD)
    before = path.read_bytes()
    dbcheck.check(path)
    assert path.read_bytes() == before


# ── advice ────────────────────────────────────────────────────────────
def test_the_advice_puts_the_fixing_order_in_the_right_order(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", BAD))
    joined = " ".join(report["advice"])
    assert "kwadratowo" in joined, "the quadratic finding has to be named as urgent"


def test_the_advice_does_not_claim_a_migration_that_was_not_run(tmp_path):
    report = dbcheck.check(build(tmp_path / "a.db", BAD))
    joined = " ".join(report["advice"]).lower()
    assert "zmigrowano" not in joined and "naprawiono" not in joined


# ── the CLI ───────────────────────────────────────────────────────────
def test_the_cli_prints_findings_and_exits_nonzero_on_errors(tmp_path, capsys):
    from ultron.cli import main

    path = build(tmp_path / "a.db", BAD)
    assert main(["db", str(path)]) == 1
    out = capsys.readouterr().out
    assert "float-money" in out
    assert "unindexed-foreign-key" in out


def test_the_cli_exits_zero_on_a_clean_schema(tmp_path, capsys):
    from ultron.cli import main

    assert main(["db", str(build(tmp_path / "a.db", GOOD))]) == 0
    assert "nic nie znalazły" in capsys.readouterr().out
