"""A page is a form, an action is a value, and a refusal names the field.

That is the whole design, and these tests are what keep it honest: the form the
engine reads has to be the form the page actually has, the plan has to fill the
right field, and a submit must never send a placeholder to a real server.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ultron import browser


LOGIN = """<html><head><title>Sign in</title></head><body><main>
<h1>Sign in</h1>
<form action="/session" method="post">
  <input type="hidden" name="csrf" value="tok123">
  <label for="u">Username</label><input id="u" name="username" required>
  <label for="p">Password</label><input id="p" name="password" type="password" required>
  <input type="checkbox" name="remember">
  <button type="submit">Log in</button>
</form>
</main></body></html>"""

SEARCH = """<html><head><title>Search</title></head><body><main>
<form action="/find" method="get">
  <input name="q" type="search" placeholder="Search the catalogue">
  <select name="sort"><option value="new">Newest</option><option value="old">Oldest</option></select>
  <button type="submit">Go</button>
</form></main></body></html>"""


# ── reading ───────────────────────────────────────────────────────────
def test_fields_are_read_with_their_kinds_and_required_marks():
    doc = browser.read_document(LOGIN, "https://example.com/login")
    form = doc.form()
    kinds = {f.name: f.kind for f in form.fields}
    assert kinds["username"] == "text"
    assert kinds["password"] == "password"
    assert kinds["remember"] == "checkbox"
    assert [f.name for f in form.fields if f.required] == ["username", "password"]


def test_a_hidden_field_is_kept_because_the_server_needs_it_back():
    """Dropping `csrf` loses the token the server sent, and every submit fails
    for a reason the user cannot see."""
    doc = browser.read_document(LOGIN, "https://example.com/login")
    assert doc.form().by_name("csrf").value == "tok123"


def test_a_label_is_read_from_the_for_attribute():
    doc = browser.read_document(LOGIN, "https://example.com/login")
    assert doc.form().by_name("username").label == "Username"


def test_select_options_are_read():
    doc = browser.read_document(SEARCH, "https://example.com/")
    assert doc.form().by_name("sort").options == ["new", "old"]


def test_a_relative_action_becomes_absolute_against_the_page():
    """`action="/session"` is relative. A submit that cannot turn it into a URL
    is a submit that fails on a form that was always correct."""
    doc = browser.read_document(LOGIN, "https://example.com/login")
    assert doc.form().action == "https://example.com/session"


def test_the_button_is_named_the_way_the_user_sees_it():
    doc = browser.read_document(LOGIN, "https://example.com/login")
    assert doc.buttons[0].label == "Log in"


def test_a_page_built_by_script_says_so_instead_of_offering_an_empty_form():
    html = """<html><body><div id="root"></div>
    <script>document.getElementById('root').innerHTML = '<form></form>'</script></body></html>"""
    doc = browser.read_document(html, "https://example.com/app")
    assert doc.needs_script


# ── acting ────────────────────────────────────────────────────────────
def test_filling_sets_the_value():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    browser.fill(state, "username", "marek")
    assert state.values["username"] == "marek"


def test_an_unknown_field_lists_the_fields_that_do_exist():
    """A refusal that does not say what the page has is a refusal that makes you
    open the page again."""
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    with pytest.raises(browser.BrowserError) as caught:
        browser.fill(state, "usernmae", "x")
    assert "username" in str(caught.value)


def test_filling_a_checkbox_is_refused_and_names_the_right_action():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    with pytest.raises(browser.BrowserError) as caught:
        browser.fill(state, "remember", "yes")
    assert "check" in str(caught.value)


def test_a_select_only_accepts_its_own_options():
    state = browser.State(document=browser.read_document(SEARCH, "https://example.com/"))
    with pytest.raises(browser.BrowserError) as caught:
        browser.fill(state, "sort", "alphabetical")
    assert "new" in str(caught.value) and "old" in str(caught.value)


def test_an_empty_required_field_blocks_the_submit_and_is_named():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    with pytest.raises(browser.BrowserError) as caught:
        browser.submit(state)
    assert "username" in str(caught.value) and "password" in str(caught.value)


def test_a_filled_form_submits_with_the_hidden_field_intact():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    browser.fill(state, "username", "marek")
    browser.fill(state, "password", "hunter2")
    payload = browser.submit(state)
    assert payload["data"] == {"csrf": "tok123", "username": "marek", "password": "hunter2"}


def test_a_ticked_checkbox_sends_on_not_an_empty_string():
    """An HTML checkbox with no value sends "on". Sending "" looks unticked to
    most servers, so the user's choice is silently dropped."""
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    browser.fill(state, "username", "m")
    browser.fill(state, "password", "p")
    browser.check(state, "remember", True)
    assert browser.submit(state)["data"]["remember"] == "on"


def test_an_unticked_checkbox_sends_nothing():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    browser.fill(state, "username", "m")
    browser.fill(state, "password", "p")
    assert "remember" not in browser.submit(state)["data"]


def test_every_action_is_in_the_history():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    browser.fill(state, "username", "m")
    browser.check(state, "remember")
    assert state.replay() == ["fill username = 'm'", "check remember"]


# ── planning ──────────────────────────────────────────────────────────
def test_a_login_goal_finds_the_login_fields_in_either_language():
    for goal in ("zaloguj się", "log in", "sign in"):
        state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
        fields = [s["field"] for s in browser.plan(state, goal) if "field" in s]
        assert fields == ["username", "password"], goal


def test_a_search_goal_finds_the_query_field():
    state = browser.State(document=browser.read_document(SEARCH, "https://example.com/"))
    fields = [s["field"] for s in browser.plan(state, "search the catalogue") if "field" in s]
    assert fields == ["q"]


def test_a_plan_never_fills_a_checkbox():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    assert "remember" not in [s.get("field") for s in browser.plan(state, "log in")]


def test_a_plan_with_no_matching_field_is_empty_not_a_guess():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    assert browser.plan(state, "download a receipt") == []


def test_a_plan_ends_with_a_submit_when_it_found_anything():
    state = browser.State(document=browser.read_document(LOGIN, "https://example.com/login"))
    assert browser.plan(state, "log in")[-1]["action"] == "submit"


# ── over a real socket ────────────────────────────────────────────────
@pytest.fixture()
def site():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def _send(self, body: bytes, status: int = 200):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path == "/robots.txt":
                return self._send(b"User-agent: *\nAllow: /\n")
            if self.path.startswith("/login"):
                return self._send(LOGIN.encode())
            if self.path.startswith("/forbidden"):
                return self._send(b"<html><body>no</body></html>", 403)
            return self._send(b"<html><body><main><p>home</p></main></body></html>")

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            seen["body"] = self.rfile.read(length).decode()
            seen["path"] = self.path
            return self._send(b"<html><head><title>Welcome</title></head><body><main><p>ok</p></main></body></html>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen
    server.shutdown()
    server.server_close()


def test_a_page_is_opened_over_http(site):
    base, _seen = site
    state = browser.open_page(base + "/login")
    assert state.document.title == "Sign in"
    assert state.document.form().by_name("username")


def test_running_a_goal_sends_a_real_post(site):
    base, seen = site
    result = browser.run(base + "/login", "log in",
                         values={"username": "marek", "password": "hunter2"}, send=True)
    assert seen["path"] == "/session"
    assert "username=marek" in seen["body"]
    assert "csrf=tok123" in seen["body"]
    assert result["response"]["status"] == 200


def test_a_placeholder_is_refused_before_it_is_sent(site):
    """POSTing the literal `<password>` is a failed login that looks like a bug
    in the password. It has to fail here instead."""
    base, seen = site
    with pytest.raises(browser.BrowserError) as caught:
        browser.run(base + "/login", "log in", values={"username": "marek"}, send=True)
    assert "password" in str(caught.value)
    assert "body" not in seen


def test_an_http_error_is_an_error_with_the_code(site):
    from ultron.scraper import ScrapeError

    base, _seen = site
    with pytest.raises(ScrapeError) as caught:
        browser.open_page(base + "/forbidden")
    assert "403" in str(caught.value)


def test_running_without_send_does_not_touch_the_network(site):
    base, seen = site
    result = browser.run(base + "/login", "log in",
                         values={"username": "m", "password": "p"}, send=False)
    assert "body" not in seen
    assert result["payload"]["data"]["username"] == "m"
