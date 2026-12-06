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
    # data-copy covers the command book (all `ultron ...`) and the quickstart,
    # which legitimately copies git and pip. Only the ultron lines are ours to
    # verify; asserting on `git clone` is a test that will always be wrong.
    ours = [c for c in page.copies if c.strip().startswith("ultron ")]
    assert ours, "no ultron commands found in the book"
    for cmd in ours:
        word = cmd.split()[1]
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


# ── the quickstart, and the scene ─────────────────────────────────────────
def test_the_quickstart_has_the_six_steps_a_newcomer_needs(page):
    html = INDEX.read_text(encoding="utf-8")
    steps = html.count('class="quick-step"')
    assert steps == 6, f"{steps} steps; six is the number the page promises"
    assert 'href="#quickstart"' in html or '#quickstart' in html


def test_every_ultron_command_in_the_quickstart_exists():
    """A first-run instruction that fails is the worst place for a typo."""
    from ultron import cli

    known = set(cli.build_parser()._subparsers._group_actions[0].choices)
    html = INDEX.read_text(encoding="utf-8")
    quick = html.split('class="quick"', 1)[1].split("</section>", 1)[0]
    commands = re.findall(r'data-copy="([^"]+)"', quick)
    assert commands, "no commands in the quickstart"
    for command in commands:
        cleaned = command.replace("&quot;", '"').replace("&amp;", "&")
        for line in cleaned.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line.startswith("ultron "):
                continue
            sub = line.split()[1]
            assert sub in known, f"quickstart runs `{line}`, which the CLI does not have"


def test_the_quickstart_mentions_both_activation_paths():
    """The Windows path is the one most readers need, and the one a Linux
    author forgets to write down."""
    html = INDEX.read_text(encoding="utf-8")
    quick = html.split('class="quick"', 1)[1].split("</section>", 1)[0]
    assert ".venv/bin/activate" in quick
    assert "Scripts" in quick


def test_the_scene_has_four_states():
    html = INDEX.read_text(encoding="utf-8")
    scene = html.split('id="scene"', 1)[1].split('id="scene-track"', 1)[0]
    assert scene.count('class="scene-state"') == 4


def test_the_first_scene_state_is_visible_without_javascript():
    """The 'on' class comes from site.js, so the CSS has to make state 0 the
    one that lays out normally. Otherwise a reader with JS off sees an empty
    box where the hero's only explanation was going to be."""
    css = (SITE / "assets" / "site.css").read_text(encoding="utf-8")
    block = css.split("/* ── the hero scene", 1)[1].split("/* ── quickstart", 1)[0]
    assert ".scene-state:first-child" in block
    assert "position: relative" in block


def test_the_scene_is_not_driven_by_a_timer():
    """Motion the reader did not ask for is what reduced-motion exists to stop.
    The scene steps on scroll, so its movement is always the reader's own."""
    js = (SITE / "assets" / "site.js").read_text(encoding="utf-8")
    block = js.split("function wireScene", 1)[1].split("\n  function ", 1)[0]
    assert "setInterval" not in block
    assert "prefers-reduced-motion" in block
    assert "scroll" in block


def test_the_hero_skill_count_matches_the_registry():
    """It said thirteen while there were sixteen."""
    from ultron.paths import builtin_skills_dir

    count = len([p for p in builtin_skills_dir().iterdir() if p.is_dir() and not p.name.startswith("_")])
    html = INDEX.read_text(encoding="utf-8")
    hero = html.split('class="hero-inner', 1)[1].split("</header>", 1)[0]
    spelled = {13: "Thirteen", 14: "Fourteen", 15: "Fifteen", 16: "Sixteen", 17: "Seventeen"}
    assert spelled[count] in hero, f"the hero does not say {spelled[count]} ({count} skills on disk)"


# ── every command the program suggests to the user must exist ─────────────
# The previous guard scanned `command="..."` and missed `action="..."`, so two
# watcher rules went on suggesting `ultron ask` for an entire release while the
# test reported green. Both fields are user-facing: one is shown as a sentence,
# the other is meant to be run. Both are checked now, and the check lives here
# because the page and the watcher are both "text the user is told to trust".
def test_every_suggested_ultron_command_exists_in_the_watcher():
    from ultron import cli, watcher

    known = set(cli.build_parser()._subparsers._group_actions[0].choices)
    source = Path(watcher.__file__).read_text(encoding="utf-8")
    suggestions = re.findall(r'(?:action|command)="(ultron [^"]+)"', source)
    assert suggestions, "no suggestions found; the pattern is wrong, not the code"
    for suggestion in suggestions:
        parts = suggestion.split()
        assert parts[1] in known, (
            f"the watcher suggests `{suggestion}`, but `{parts[1]}` is not a subcommand"
        )


def test_the_disk_rule_points_at_the_read_only_report():
    """It used to say `ultron ask 'co zajmuje miejsce'`. The right answer is
    `ultron space`, which exists and deletes nothing."""
    from ultron import watcher

    source = Path(watcher.__file__).read_text(encoding="utf-8")
    assert "ultron space" in source
    assert "ask 'co zajmuje" not in source


# ── the tool table is written by hand, so it has to be checked ────────────
def test_the_tool_table_matches_the_tools_the_agent_actually_has():
    """The page's claim to honesty is "this is the whole list". A hand-written
    table drifts the moment a tool is added, and it drifts silently — the page
    keeps saying "twenty-three" with a straight face. This is the check that
    makes the sentence true rather than merely written."""
    import inspect

    from ultron.agent import Agent

    in_code = set(re.findall(r'name[\"\']?\s*:\s*[\"\'](ultron_[a-z_]+)', inspect.getsource(Agent._build_tools)))
    assert len(in_code) >= 20, f"only found {len(in_code)} tools; the regex is wrong"

    html = INDEX.read_text(encoding="utf-8")
    table = html.split('id="tools"', 1)[1].split("</section>", 1)[0]
    on_page = set(re.findall(r"<b>(ultron_[a-z_]+)</b>", table))

    assert on_page == in_code, (
        f"missing from the page: {sorted(in_code - on_page)}; "
        f"on the page but not in the code: {sorted(on_page - in_code)}"
    )


def test_the_tool_count_on_the_page_matches_the_table():
    """Both numbers are prose. They have to agree with the table, which has to
    agree with the code (above)."""
    html = INDEX.read_text(encoding="utf-8")
    table = html.split('id="tools"', 1)[1].split("</section>", 1)[0]
    count = len(re.findall(r"<b>ultron_[a-z_]+</b>", table))
    spelled = {20: "Twenty", 21: "Twenty-one", 22: "Twenty-two", 23: "Twenty-three",
               24: "Twenty-four", 25: "Twenty-five"}
    assert f"{spelled[count]} tools" in table, f"the table has {count} rows but says something else"


# ── the command filter ────────────────────────────────────────────────────
def test_the_command_book_has_a_filter_wired_to_a_list():
    html = INDEX.read_text(encoding="utf-8")
    assert 'id="cmd-search"' in html
    assert 'id="cmd-list"' in html
    # The count is what tells the reader the filter did something; without it
    # a narrow result looks like a short section.
    assert 'id="cmd-count"' in html
    assert 'id="cmd-empty"' in html


def test_every_command_card_is_inside_the_filtered_list():
    """A card outside #cmd-list is a command the filter cannot find, so
    searching for it hides the one thing the reader wanted."""
    html = INDEX.read_text(encoding="utf-8")
    section = html.split('id="commands"', 1)[1].split("</section>", 1)[0]
    in_list = section.split('id="cmd-list"', 1)[1]
    assert in_list.count('class="cmd-card') == section.count('class="cmd-card'), (
        "some command cards sit outside the filtered list"
    )


def test_the_filter_does_not_need_a_server():
    """The cards are already in the page; a filter that asks the network is a
    filter that breaks when the network does."""
    js = (SITE / "assets" / "site.js").read_text(encoding="utf-8")
    block = js.split("function wireCommandFilter", 1)[1].split("\n  function ", 1)[0]
    for forbidden in ("fetch(", "XMLHttpRequest", "await "):
        assert forbidden not in block, f"the filter uses {forbidden}"


def test_the_filter_announces_its_result_to_a_screen_reader():
    html = INDEX.read_text(encoding="utf-8")
    assert 'aria-live="polite"' in html, "a count that changes silently is invisible to a reader"


def test_the_filter_placeholder_translates():
    """The language switch rewrites text content. A placeholder is an
    attribute, so it needs its own pass in site.js — and its own test."""
    js = (SITE / "assets" / "site.js").read_text(encoding="utf-8")
    html = INDEX.read_text(encoding="utf-8")
    assert "data-en-ph" in html
    assert "data-en-ph" in js and "setAttribute(\"placeholder\"" in js


# ── the generated CLI reference ───────────────────────────────────────────
# The command book was eighteen hand-picked commands while the CLI had
# thirty-eight. The eighteen were real (a test runs each one), but the page
# never said it was a selection, so twenty commands were undiscoverable.
# The reference table is generated from the parser, and this is what keeps it
# generated: a stale checked-in copy is a red build, not a quiet lie.
def test_the_cli_reference_lists_every_subcommand():
    from ultron import cli

    html = INDEX.read_text(encoding="utf-8")
    block = html.split("<!-- BEGIN GENERATED COMMANDS -->", 1)[1].split(
        "<!-- END GENERATED COMMANDS -->", 1
    )[0]
    on_page = set(re.findall(r"<code>([a-z]+)</code>", block))

    parser = cli.build_parser()
    in_cli = set()
    for action in parser._subparsers._group_actions:  # type: ignore[attr-defined]
        in_cli.update(choice.dest for choice in action._choices_actions)  # type: ignore[attr-defined]

    assert on_page == in_cli, (
        f"missing from the page: {sorted(in_cli - on_page)}; "
        f"on the page but not in the CLI: {sorted(on_page - in_cli)}"
    )


def test_the_cli_reference_is_up_to_date():
    """Run `python tools/stamp_commands.py --write` after adding a command."""
    import importlib.util

    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location(
        "stamp_commands", root / "tools" / "stamp_commands.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    html = INDEX.read_text(encoding="utf-8")
    current = module.render()
    pattern = re.compile(
        re.escape(module.BEGIN) + r".*?" + re.escape(module.END), re.DOTALL
    )
    match = pattern.search(html)
    assert match is not None, "the generated block is missing from the page"
    assert match.group(0) == current, (
        "the reference table is stale; run python tools/stamp_commands.py --write"
    )


def test_the_reference_count_matches_the_rows():
    html = INDEX.read_text(encoding="utf-8")
    block = html.split("<!-- BEGIN GENERATED COMMANDS -->", 1)[1].split(
        "<!-- END GENERATED COMMANDS -->", 1
    )[0]
    rows = block.count('class="ref-row"')
    counted = re.search(r"(\d+) commands, generated", block)
    assert counted is not None
    assert int(counted.group(1)) == rows


def test_every_reference_row_is_translated():
    """A row that exists in English only turns into an English sentence in the
    middle of a Polish page, which is worse than not translating the section."""
    html = INDEX.read_text(encoding="utf-8")
    block = html.split("<!-- BEGIN GENERATED COMMANDS -->", 1)[1].split(
        "<!-- END GENERATED COMMANDS -->", 1
    )[0]
    assert block.count("data-en=") == block.count("data-pl=") == block.count('class="ref-row"') + 1
