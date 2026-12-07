"""A scraper is judged by what it leaves out.

Any regex can return the whole HTML. The value is that the navigation bar, the
cookie banner and the script tags are *not* in the answer — and that the limits
hold before the process dies, not after.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ultron import scraper


ARTICLE = """<html><head><title>Real Article</title><style>p{}</style></head><body>
<nav><a href="/menu">Menu</a><a href="/login">Login</a></nav>
<header><h1>Site name</h1></header>
<main>
  <h1>The actual heading</h1>
  <p>First paragraph with enough text to look like prose and not a label.</p>
  <p>Second paragraph, also long enough for the content score to prefer main.</p>
  <ul><li>first item</li><li>second item</li></ul>
  <table><tr><th>name</th><th>value</th></tr><tr><td>a</td><td>1</td></tr></table>
  <pre>code_sample()</pre>
</main>
<aside><p>Related junk that should never be in the answer.</p></aside>
<footer><p>Footer junk.</p></footer>
<script>evil()</script>
</body></html>"""


# ── extraction ────────────────────────────────────────────────────────
def test_the_heading_survives_even_though_it_is_only_a_text_child():
    """`<h1>Head</h1>` has no `text` attribute — the parser appends `#text`
    children. Skipping those emptied every heading in the first version."""
    text = scraper.to_text(scraper.parse_html("<h1>Head</h1>"))
    assert text == "# Head"


def test_the_navigation_footer_and_aside_are_not_in_the_answer():
    tree = scraper._strip_chrome(scraper.parse_html(ARTICLE))
    text = scraper.to_text(scraper.main_content(tree))
    assert "The actual heading" in text
    assert "Menu" not in text
    assert "Footer junk" not in text
    assert "Related junk" not in text


def test_a_script_is_never_read_as_text():
    text = scraper.to_text(scraper.parse_html("<body><p>real</p><script>evil()</script></body>"))
    assert "evil" not in text


def test_paragraphs_stay_separate_instead_of_becoming_one_line():
    """A paragraph that absorbs the rest of the page is the failure mode of
    reading every block with the recursive text function."""
    tree = scraper._strip_chrome(scraper.parse_html(ARTICLE))
    text = scraper.to_text(scraper.main_content(tree))
    assert "First paragraph" in text and "Second paragraph" in text
    assert "First paragraph with enough text to look like prose and not a label. Second" not in text


def test_lists_keep_their_bullets():
    text = scraper.to_text(scraper.parse_html("<ul><li>alpha</li><li>beta</li></ul>"))
    assert "- alpha" in text and "- beta" in text


def test_a_table_row_reads_as_a_row():
    text = scraper.to_text(scraper.parse_html("<table><tr><td>a</td><td>1</td></tr></table>"))
    assert "a | 1" in text


def test_the_title_is_read_from_head_not_from_the_first_h1():
    assert scraper.title_of(scraper.parse_html(ARTICLE)) == "Real Article"


def test_main_is_preferred_over_body_when_it_has_any_prose():
    tree = scraper._strip_chrome(scraper.parse_html(ARTICLE))
    assert scraper.main_content(tree).tag in {"main", "article"}


def test_a_page_with_no_main_falls_back_to_the_busiest_container():
    html = "<body><div>tiny</div><div>" + "<p>" + "word " * 60 + "</p></div></body>"
    tree = scraper._strip_chrome(scraper.parse_html(html))
    text = scraper.to_text(scraper.main_content(tree))
    assert "word" in text


# ── selectors ─────────────────────────────────────────────────────────
def test_a_tag_selector_finds_elements():
    root = scraper.parse_html(ARTICLE)
    assert len(scraper.select(root, "p")) == 4


def test_a_descendant_selector_narrows():
    root = scraper.parse_html(ARTICLE)
    assert len(scraper.select(root, "main li")) == 2


def test_class_and_id_selectors_match():
    root = scraper.parse_html('<div class="card"><a id="go" href="/x">t</a></div>')
    assert len(scraper.select(root, ".card a#go")) == 1
    assert len(scraper.select(root, "a#go")) == 1
    assert scraper.select(root, "a#missing") == []


def test_a_selector_that_cannot_be_understood_raises_instead_of_returning_nothing():
    """A selector matching nothing and a selector never understood look the same
    to a caller, which is how a scrape silently produces empty fields."""
    root = scraper.parse_html("<div>t</div>")
    with pytest.raises(scraper.ScrapeError) as caught:
        scraper.select(root, "div:not(.x)")
    assert "does not support" in str(caught.value)


def test_field_extraction_keeps_every_match_for_a_field():
    fields = scraper.extract_fields(ARTICLE, {"heading": "h1", "items": "li", "cell": "td"})
    assert fields["items"] == ["first item", "second item"]
    assert fields["cell"] == ["a", "1"]


# ── robots.txt ────────────────────────────────────────────────────────
def test_a_disallow_is_honoured_and_names_the_rule():
    policy = scraper.Robots("User-agent: *\nDisallow: /private\n")
    allowed, rule = policy.allows("/private/secret")
    assert not allowed
    assert "Disallow: /private" in rule


def test_no_robots_file_is_an_allow():
    assert scraper.Robots("").allows("/anything")[0]


def test_disallow_all_blocks_everything():
    allowed, rule = scraper.Robots("User-agent: *\nDisallow: /\n").allows("/")
    assert not allowed and "/" in rule


def test_crawl_delay_is_read_so_the_next_request_waits():
    assert scraper.Robots("User-agent: *\nCrawl-delay: 2\n").delay == 2.0


def test_an_unmatched_path_is_allowed():
    assert scraper.Robots("User-agent: *\nDisallow: /admin\n").allows("/blog")[0]


# ── over a real socket ────────────────────────────────────────────────
@pytest.fixture()
def site():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):  # noqa: N802
            if self.path == "/robots.txt":
                body = b"User-agent: *\nDisallow: /private\n"
            elif self.path == "/private":
                body = b"<html><body><p>secret</p></body></html>"
            elif self.path == "/":
                body = b'<html><head><title>T</title></head><body><main><h1>H</h1>'
                body += b"<p>" + b"prose " * 60 + b'</p><a href="/a">a</a></main></body></html>'
            else:
                body = b"<html><head><title>" + self.path.encode() + b"</title></head><body>"
                body += b"<main><p>" + b"prose " * 60 + b"</p></main></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_a_real_request_returns_text_and_a_title(site):
    page = scraper.scrape(site + "/")
    assert page.status == 200
    assert page.title == "T"
    assert "# H" in page.text
    assert page.bytes_read > 0


def test_robots_disallow_refuses_over_http_and_says_why(site):
    with pytest.raises(scraper.ScrapeError) as caught:
        scraper.scrape(site + "/private")
    assert "robots.txt says no" in str(caught.value)


def test_ignore_robots_is_explicit_and_needed_to_override(site):
    page = scraper.scrape(site + "/private", ignore_robots=True)
    assert "secret" in page.text


def test_crawl_keeps_to_the_host_and_respects_the_limit(site):
    pages = scraper.crawl(site + "/", depth=1, limit=2, delay=0)
    assert len(pages) == 2
    assert all(p.url.startswith(site) for p in pages)


def test_crawl_at_depth_zero_reads_one_page(site):
    assert len(scraper.crawl(site + "/", depth=0, delay=0)) == 1


def test_a_missing_page_is_an_error_not_an_empty_page():
    """The fixture site answers 200 everywhere, so the 404 has to be provoked
    with a closed port: a scraper that returns "" for an unreachable host is a
    scraper whose caller cannot tell "empty page" from "nothing happened"."""
    with pytest.raises(scraper.ScrapeError):
        scraper.scrape("http://127.0.0.1:1/nothing-listens-here")


def test_only_http_and_https_are_fetched():
    with pytest.raises(scraper.ScrapeError):
        scraper.fetch("file:///etc/passwd")


# ── the CLI ───────────────────────────────────────────────────────────
def test_the_cli_prints_the_text_of_a_page(site, capsys):
    from ultron.cli import main

    assert main(["read", site + "/"]) == 0
    out = capsys.readouterr().out
    assert "# H" in out
    assert "prose" in out


def test_the_cli_reports_a_refusal_with_a_nonzero_exit_code(site):
    from ultron.cli import main

    assert main(["read", site + "/private"]) != 0
