"""The landing page is a claim about the program.

These tests keep the page from drifting away from the code — a nav link to a
section that no longer exists, a command in the book that the CLI does not
accept, or a language switch that loses a number. They read the HTML and the
parser, never the network.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parent.parent / "site"
INDEX = SITE / "index.html"


class _Collect(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids: set[str] = set()
        self.hrefs: list[str] = []
        self.copies: list[str] = []
        self.nums: list[str] = []
        self._in_num = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.add(a["id"])
        if tag == "a" and a.get("href", "").startswith("#"):
            self.hrefs.append(a["href"][1:])
        if "data-copy" in a:
            self.copies.append(a["data-copy"])
        if tag == "b" and a.get("class") == "num":
            self._in_num = True

    def handle_endtag(self, tag):
        if tag == "b":
            self._in_num = False

    def handle_data(self, data):
        if self._in_num and data.strip():
            self.nums.append(data.strip())


@pytest.fixture(scope="module")
def page():
    p = _Collect()
    p.feed(INDEX.read_text(encoding="utf-8"))
    return p


def test_every_anchor_points_at_something(page):
    missing = sorted({h for h in page.hrefs if h and h not in page.ids})
    assert not missing, f"nav points at ids that do not exist: {missing}"


def test_the_section_markers_are_sequential(page):
    """A gap in 01..13 means a section was renumbered and the other not."""
    nums = [int(n) for n in page.nums]
    assert nums, "no numbered section markers found"
    assert nums == list(range(1, len(nums) + 1)), nums


def test_the_tool_section_lists_exactly_the_agent_tools(page):
    """The page says 'nineteen tools'. Count what the agent actually exposes."""
    src = (SITE.parent / "src" / "ultron" / "agent.py").read_text(encoding="utf-8")
    names = set(re.findall(r'name["\']?\s*:\s*["\'](ultron_[a-z_]+)["\']', src))
    html = INDEX.read_text(encoding="utf-8")
    listed = set(re.findall(r"<b>(ultron_[a-z_]+)</b>", html))
    assert listed, "no tool names on the page"
    assert listed == names, f"page says {listed ^ names} differently"


def test_every_command_in_the_book_is_a_real_subcommand(page):
    from ultron import cli

    parser = cli.build_parser() if hasattr(cli, "build_parser") else None
    if parser is None:
        pytest.skip("cli has no build_parser(); command book checked elsewhere")
    known = set(parser._subparsers._group_actions[0].choices)
    for cmd in page.copies:
        word = cmd.split()[0] if cmd.split()[0] != "ultron" else cmd.split()[1]
        assert word in known, f"{cmd!r}: no such subcommand {word!r}"


def test_the_page_does_not_call_out_to_the_network():
    """It is a static page; a font CDN is a tracking pixel with extra steps."""
    html = INDEX.read_text(encoding="utf-8")
    external = re.findall(r'(?:src|href)="(https?://[^"]+)"', html)
    allowed = "https://github.com/rejson59/ultron"
    stray = [u for u in external if not u.startswith(allowed)]
    assert not stray, f"the page would fetch from {stray}"


def test_every_stylesheet_and_script_is_local(page):
    """A <link> or <script> pointing off-site is the thing that actually costs
    privacy and load time; plain <a href> links are just navigation."""
    html = INDEX.read_text(encoding="utf-8")
    assets = re.findall(r'<(?:script|link)[^>]*?(?:src|href)="([^"]+)"', html)
    remote = [a for a in assets if a.startswith(("http://", "https://", "//"))]
    assert not remote, f"remote assets: {remote}"


def test_both_languages_cover_the_same_nodes(page):
    html = INDEX.read_text(encoding="utf-8")
    assert '<html lang="en">' in html
    en = len(re.findall(r"data-en=", html))
    pl = len(re.findall(r"data-pl=", html))
    assert en == pl, f"{en - pl} nodes would keep their English text in Polish"


# ── numbers on the page ───────────────────────────────────────────────────
def test_the_test_count_is_counted_not_typed():
    """A page that says '156 automated tests' when there are 595 is not a
    stale detail; it is a false claim in the place a reader looks for
    evidence. The number must arrive from the build, never from a commit."""
    html = INDEX.read_text(encoding="utf-8")
    assert "@@TESTS@@" in html, "the placeholder was replaced by hand; it will go stale again"
    assert not re.search(r">\d+ automated tests", html), \
        "a hard-coded test count is back on the page"


def test_the_stamper_replaces_every_placeholder_and_nothing_else(tmp_path):
    import importlib.util

    module_path = Path(__file__).resolve().parent.parent / "tools" / "stamp_site.py"
    spec = importlib.util.spec_from_file_location("stamp_site", module_path)
    assert spec and spec.loader
    stamp_site = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stamp_site)

    page = tmp_path / "index.html"
    page.write_text("a @@TESTS@@ b @@TESTS@@ c", encoding="utf-8")
    assert stamp_site.stamp(page, 599) is True
    assert page.read_text(encoding="utf-8") == "a 599 b 599 c"
    # Idempotent on a file with nothing left to stamp.
    assert stamp_site.stamp(page, 599) is False


# ── the README lists the CLI it actually has ──────────────────────────────
def test_the_readme_does_not_advertise_commands_that_do_not_exist():
    """The README's CLI block is the page people copy from. A command that is
    in there and not in the parser is a support ticket with a typo in it."""
    import re as _re

    from ultron import cli

    readme = (INDEX.parent.parent / "README.md").read_text(encoding="utf-8")
    parser = cli.build_parser()
    known = set(parser._subparsers._group_actions[0].choices)

    block = readme.split("## CLI", 1)[1].split("## Safety model", 1)[0]
    advertised = set(_re.findall(r"^ultron ([a-z]+)", block, _re.M))
    assert advertised, "no commands found in the README block"
    unknown = sorted(advertised - known)
    assert not unknown, f"the README advertises {unknown}, which the CLI does not have"


def test_the_readme_mentions_every_top_level_command():
    """Not every command needs a paragraph, but a reader comparing the two
    surfaces should not find one missing altogether."""
    from ultron import cli

    readme = (INDEX.parent.parent / "README.md").read_text(encoding="utf-8")
    known = set(cli.build_parser()._subparsers._group_actions[0].choices)
    # Internal/host-only entry points a README has no business documenting.
    internal = {"re"}
    missing = sorted(known - internal - {c for c in known if f"ultron {c}" in readme})
    assert not missing, f"the CLI has {missing}, the README never mentions them"


# ── the terminal demo is not fiction ──────────────────────────────────────
def test_the_demo_shows_the_current_version_not_an_old_one():
    """It said 'current: 0.2.0 · latest: 0.3.0' while the package was 0.4.5.
    A demo is a claim about what the program prints, so it has to age with it."""
    import tomllib

    version = tomllib.loads((INDEX.parent.parent / "pyproject.toml").read_text())["project"]["version"]
    html = INDEX.read_text(encoding="utf-8")
    assert f"current:  {version}" in html or f"current: {version}" in html, \
        f"the demo does not show the real version ({version})"


def test_the_demo_shows_that_a_restore_prints_a_plan_and_stops():
    html = INDEX.read_text(encoding="utf-8")
    assert "Nothing has been started. Add --apply to do it." in html


def test_the_demo_says_the_disk_report_removes_nothing():
    html = INDEX.read_text(encoding="utf-8")
    assert "nothing was removed" in html


def test_the_demo_does_not_pretend_a_network_scan_ran():
    """The honest default is no probe; showing ports without --probe would
    advertise behaviour the program does not have."""
    html = INDEX.read_text(encoding="utf-8")
    demo = html.split('class="term-body"', 1)[1].split("</div>\n    </div>", 1)[0]
    assert "Ports were not probed" in demo
