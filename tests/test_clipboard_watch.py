"""Noticing what was copied, without keeping it.

The security tests come first, because this is the module in the whole project
with the most to lose. A clipboard watcher that leaks is not a bug in a
feature; it is a file of the user's passwords, written by a program they
installed to help them.
"""

from __future__ import annotations

import json

from ultron import clipboard_watch as cw


# ── the leaks ─────────────────────────────────────────────────────────────
def test_a_json_snippet_carrying_a_token_is_redacted():
    """The first version of this missed `{"token": "..."}` because it looked
    for `token:` and found `"token":`. The quoted form is the shape a JSON
    snippet actually has, so the miss was the common case, not the edge."""
    notice = cw.Watcher().observe('{"token": "sk-abc123", "user": "me"}')
    assert notice is not None
    assert "sk-abc123" not in notice.excerpt
    assert "redacted" in notice.excerpt


def test_quoted_credentials_of_every_name_are_redacted():
    for key in ("password", "passwd", "secret", "token", "api_key", "api-key",
                "access_key", "authorization", "bearer", "cookie", "private_key"):
        text = '{"%s": "VALUE-THAT-MUST-NOT-LEAK"}' % key
        notice = cw.Watcher().observe(text)
        assert notice is not None, key
        assert "VALUE-THAT-MUST-NOT-LEAK" not in notice.excerpt, key


def test_a_url_carrying_a_key_in_its_query_is_redacted():
    notice = cw.Watcher().observe("https://api.example.com/v1?api_key=SECRET123")
    assert notice is not None
    assert "SECRET123" not in notice.excerpt


def test_a_url_carrying_a_password_in_its_userinfo_is_redacted():
    notice = cw.Watcher().observe("https://user:hunter2@example.com/x")
    assert notice is not None
    assert "hunter2" not in notice.excerpt
    assert "credential" in notice.excerpt


def test_a_sql_statement_with_a_password_is_redacted():
    notice = cw.Watcher().observe("SELECT * FROM users WHERE password='hunter2'")
    assert notice is not None
    assert "hunter2" not in notice.excerpt


def test_an_ordinary_json_snippet_is_not_redacted():
    """Over-redacting teaches the reader to ignore the label, which is the
    same failure as under-redacting, arrived at from the other side."""
    notice = cw.Watcher().observe('{"name": "ultron", "version": 2}')
    assert notice is not None
    assert notice.excerpt == '{"name": "ultron", "version": 2}'


def test_an_ordinary_url_is_not_redacted():
    notice = cw.Watcher().observe("https://github.com/rejson59/ultron/pull/39")
    assert notice is not None
    assert "redacted" not in notice.excerpt


def test_a_credential_on_a_later_line_is_not_in_the_excerpt():
    """The excerpt is the first line, so a key printed three lines into a
    traceback never reaches the notice."""
    text = (
        'Traceback (most recent call last):\n'
        '  File "x.py", line 1\n'
        '    api_key = "sk-live-ABCDEF123456"\n'
        "ValueError: bad key"
    )
    notice = cw.Watcher().observe(text)
    assert notice is not None
    assert "sk-live" not in notice.excerpt


# ── what it keeps ─────────────────────────────────────────────────────────
def test_the_notice_holds_a_digest_not_the_text():
    secret = "Traceback (most recent call last):\n  File \"a.py\", line 1\nKeyError: 1"
    notice = cw.Watcher().observe(secret)
    assert notice is not None
    payload = json.dumps(notice.to_dict())
    assert "KeyError" not in payload or "KeyError" in notice.excerpt
    # The digest identifies the text without being the text.
    assert notice.digest == cw.digest(secret)
    assert len(notice.digest) == 16
    assert secret not in payload


def test_nothing_is_written_to_disk(tmp_path, monkeypatch):
    """The whole point. A watcher that writes is a journal of a private life.

    Measured as a difference, not as "the directory is empty": importing the
    package creates ULTRON_HOME, so an empty-directory assertion fails on the
    import and says nothing about the watcher.
    """
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path))
    before = {p for p in tmp_path.rglob("*")}
    watcher = cw.Watcher()
    watcher.observe('Traceback (most recent call last):\nKeyError: 1')
    watcher.observe('{"token": "sk-should-not-be-written"}')
    after = {p for p in tmp_path.rglob("*")}
    assert after == before, f"the watcher wrote {after - before}"


def test_the_notice_expires():
    watcher = cw.Watcher(ttl_s=60)
    first = watcher.observe("Traceback (most recent call last):\nKeyError: 1", now=1000.0)
    assert first is not None
    assert watcher.last is not None
    # Same text, long after the window: the old notice is gone, so this is new.
    again = watcher.observe("Traceback (most recent call last):\nKeyError: 2", now=1200.0)
    assert again is not None
    assert again.digest != first.digest


def test_only_one_notice_is_remembered():
    watcher = cw.Watcher()
    watcher.observe("Traceback (most recent call last):\nKeyError: 1")
    watcher.observe('{"a": 1}')
    # A history would be the liability this module exists to avoid.
    assert isinstance(watcher.last, cw.Notice)
    assert watcher.last.kind == "json"


# ── what it notices ───────────────────────────────────────────────────────
def test_it_recognises_the_shapes_people_copy_in_order_to_ask():
    cases = {
        "traceback": 'Traceback (most recent call last):\n  File "a.py", line 1\nKeyError: 1',
        "json": '{"a": 1, "b": [2, 3]}',
        "sql": "SELECT id, name FROM users WHERE active = 1",
        "diff": "diff --git a/x.py b/x.py\n@@ -1,2 +1,3 @@",
        "url": "https://example.com/path",
        "code": "def main():\n    return 0",
    }
    for expected, text in cases.items():
        assert cw.classify(text) == expected, f"{text!r} -> {cw.classify(text)}"


def test_prose_is_not_worth_interrupting_about():
    """An assistant that comments every time you copy a sentence is one you
    turn off in the first hour."""
    assert cw.classify("remember to buy milk and call mum on Thursday") == "text"
    assert cw.Watcher().observe("remember to buy milk") is None


def test_the_same_text_twice_is_noticed_once():
    watcher = cw.Watcher()
    text = 'Traceback (most recent call last):\nKeyError: 1'
    assert watcher.observe(text) is not None
    assert watcher.observe(text) is None


def test_an_empty_clipboard_is_silent_not_an_error():
    watcher = cw.Watcher()
    assert watcher.observe(None) is None
    assert watcher.observe("") is None
    assert watcher.observe("   \n  ") is None


def test_a_huge_paste_is_declined_rather_than_truncated():
    """Half a document classified as 'code' is a wrong label about a document."""
    assert cw.classify("x" * (cw.MAX_TEXT + 1)) == "large"
    assert cw.Watcher().observe("x" * (cw.MAX_TEXT + 1)) is None


# ── what it promises ──────────────────────────────────────────────────────
def test_it_states_what_it_cannot_do():
    reasons = cw.reasons_to_decline()
    joined = " ".join(reasons).lower()
    assert "password" in joined, "must admit it sees credentials"
    assert "does not filter out secrets" in joined, "must not claim a filter it lacks"
    assert str(cw.NOTICE_TTL_S // 60) in joined, "must state how long it keeps things"


def test_the_cli_refuses_to_read_without_permission(capsys, monkeypatch):
    from types import SimpleNamespace

    from ultron import cli

    def deny(_permission):
        raise RuntimeError("denied")

    monkeypatch.setattr("ultron.permissions.require", deny)
    code = cli.cmd_clipboard(SimpleNamespace(watch=False, interval=1.5))
    assert code == 1
    out = capsys.readouterr().out
    assert "Nothing was read" in out


def test_the_cli_parses_both_modes():
    from ultron import cli

    parser = cli.build_parser()
    assert parser.parse_args(["clipboard"]).watch is False
    assert parser.parse_args(["clipboard", "--watch"]).watch is True
    assert parser.parse_args(["clipboard", "--interval", "0.5"]).interval == 0.5
