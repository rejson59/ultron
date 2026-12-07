"""Read a web page as text, without a browser and without dependencies.

Brahma ships a stealth web scraper. This is the honest half of that: it fetches
a page, finds the main content, and turns it into something readable — headings,
paragraphs, lists, tables — with the navigation and the cookie banner thrown
away. It does not try to look like a browser, and it does not claim to.

Three rules it does follow, because a scraper without them is a nuisance:

* **robots.txt is checked** before a fetch, and a disallowed path is refused
  with the rule that refused it. ``--ignore-robots`` exists for a page you own;
  it is not the default.
* **One host at a time, with a delay.** A crawl that fires ten requests a second
  is a denial of service with extra steps.
* **A size ceiling and a timeout.** A page that never ends is a page that
  exhausts memory, and the point of a ceiling is that it holds before the
  process dies rather than after.

The extraction is a small, explicit HTML parser rather than a regex: nesting is
what makes "find the main content" possible at all, and a regex cannot see
nesting. It is not a conforming HTML5 parser — it is a parser that gets the
common case right and says so when it does not.

CSS selectors are supported to the extent that ``selectorlib``-style scraping
needs them: tag, ``#id``, ``.class``, and descendant combinators. Anything
fancier raises rather than silently returning nothing, because a selector that
matches nothing and a selector that was never understood look the same to a
caller.
"""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Sequence, Tuple

USER_AGENT = "Ultron/0.5 (+local assistant; one request at a time)"
MAX_BYTES = 3_000_000
TIMEOUT = 15.0

#: Tags whose content is never page text. Script and style are the obvious ones;
#: `nav`, `aside` and `footer` are here because a scraped page that begins with
#: twelve menu items is a page nobody will read.
DROP_TAGS = {"script", "style", "noscript", "svg", "iframe", "form", "button", "select"}
CHROME_TAGS = {"nav", "aside", "footer", "header"}
BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "li", "tr", "br", "h1", "h2", "h3",
    "h4", "h5", "h6", "blockquote", "pre", "dt", "dd", "table", "ul", "ol",
}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "source", "area", "base", "col"}


class ScrapeError(RuntimeError):
    """The page could not be read, and the reason is the message."""


# ── a tree that knows its parents ─────────────────────────────────────
@dataclass
class Node:
    tag: str
    attrs: Dict[str, str] = field(default_factory=dict)
    children: List["Node"] = field(default_factory=list)
    text: str = ""

    def classes(self) -> List[str]:
        return (self.attrs.get("class") or "").split()

    def find_all(self, predicate) -> List["Node"]:
        found: List[Node] = []
        for child in self.children:
            if predicate(child):
                found.append(child)
            found.extend(child.find_all(predicate))
        return found

    def all_text(self) -> str:
        parts: List[str] = []
        if self.text:
            parts.append(self.text)
        for child in self.children:
            parts.append(child.all_text())
        return " ".join(p for p in parts if p)


class _Tree(HTMLParser):
    """Builds a Node tree. Tolerant of unclosed tags, which most pages have."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack: List[Node] = [self.root]

    def handle_starttag(self, tag: str, attrs: Sequence[Tuple[str, Optional[str]]]) -> None:
        node = Node(tag, {k.lower(): (v or "") for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: Sequence[Tuple[str, Optional[str]]]) -> None:
        node = Node(tag, {k.lower(): (v or "") for k, v in attrs})
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        # Pop to the nearest matching open tag, and only if one exists: a stray
        # `</div>` must not swallow the rest of the document.
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.stack[-1].children.append(Node("#text", text=data))


def parse_html(html: str) -> Node:
    tree = _Tree()
    tree.feed(html)
    tree.close()
    return tree.root


# ── choosing what to read ─────────────────────────────────────────────
def _strip_chrome(root: Node) -> Node:
    """Drop the navigation, the sidebars and the footer.

    In place, on the parsed tree, before extraction. The alternative — filtering
    the text afterwards — cannot tell a sentence from a menu item.
    """
    def prune(node: Node) -> None:
        kept: List[Node] = []
        for child in node.children:
            if child.tag in DROP_TAGS or child.tag in CHROME_TAGS:
                continue
            prune(child)
            kept.append(child)
        node.children = kept

    prune(root)
    return root


def _score(node: Node) -> int:
    """How much of this looks like prose rather than a layout."""
    total = 0
    for child in node.find_all(lambda n: n.tag == "p" or n.tag == "li"):
        total += len(child.all_text())
    return total


def _own_prose(node: Node) -> int:
    """Prose directly inside this node.

    `_score` counts the whole subtree, so `<html>` always beats `<main>` and
    `main_content` returned the root. Ranking  has to be done on the node's own
    paragraphs, then the busiest subtree wins on merit rather than on size.
    """
    total = 0
    for child in node.children:
        if child.tag in ("p", "li", "h1", "h2", "h3"):
            total += len(child.all_text())
    return total


def main_content(root: Node) -> Node:
    """The `<main>`/`<article>` if there is one, else the container with the most prose."""
    for tag in ("main", "article"):
        found = root.find_all(lambda n, t=tag: n.tag == t)
        if found:
            best = max(found, key=_score)
            if _score(best) >= 120:
                return best
    # No landmark: the winner is whichever node has the most of its *own* prose.
    # Comparing subtrees would always pick the outermost element.
    scored = [(node, _own_prose(node)) for node in root.find_all(lambda n: True)]
    scored = [(node, score) for node, score in scored if score > 0]
    if not scored:
        return root
    best, best_score = max(scored, key=lambda pair: pair[1])
    return best if best_score >= 120 else root


# ── turning a tree into text ──────────────────────────────────────────
def _inline(node: Node) -> str:
    """The text of one element, with its children's text in reading order.

    Text arrives as ``#text`` *children*, not as a ``text`` attribute — the
    parser appends it that way. Skipping `#text` here is why `<h1>Head</h1>`
    came back empty and the heading vanished from every extracted page.
    """
    parts: List[str] = []
    if node.text:
        parts.append(node.text)
    for child in node.children:
        if child.tag == "#text":
            if child.text.strip():
                parts.append(child.text)
            continue
        if child.tag == "a" and (child.attrs.get("href") or "").startswith("#"):
            continue
        parts.append(_inline(child))
    text = " ".join(p for p in parts if p)
    return re.sub(r"\s+", " ", text).strip()


def _own_text(node: Node) -> str:
    """The text directly inside this element, not inside its block children.

    `_inline` reads a whole subtree, which is right for a table cell and wrong
    for a paragraph: a `<p>` that contains a `<div>` would otherwise swallow the
    div's text and print it twice, once as the paragraph and once as the div.
    """
    parts: List[str] = []
    if node.text:
        parts.append(node.text)
    for child in node.children:
        if child.tag == "#text":
            parts.append(child.text)
        elif child.tag not in BLOCK_TAGS and child.tag not in HEADINGS:
            parts.append(_inline(child))
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def to_text(node: Node, *, indent: int = 0) -> str:
    """Readable text: headings keep their level, lists keep their dots.

    Each block element contributes its own text once. The previous version called
    `_inline` on every block, so one paragraph absorbed the rest of the page and
    the whole article came out as one line.
    """
    out: List[str] = []

    def walk(current: Node, depth: int) -> None:
        for child in current.children:
            # `_strip_chrome` removes these too, but `to_text` is public and gets
            # called on raw trees: a script must not become page text because
            # the caller forgot to prune.
            if child.tag in DROP_TAGS:
                continue
            if child.tag == "#text":
                loose = re.sub(r"\s+", " ", child.text).strip()
                if loose:
                    out.append(loose)
                continue
            kind = child.tag
            if kind in HEADINGS:
                line = _own_text(child)
                if line:
                    out.append("#" * int(kind[1]) + " " + line)
                    out.append("")
            elif kind == "li":
                line = _own_text(child)
                if line:
                    out.append(" " * depth + "- " + line)
            elif kind == "tr":
                cells = [_own_text(c) for c in child.children if c.tag in ("td", "th")]
                cells = [c for c in cells if c]
                if cells:
                    out.append(" " * depth + " | ".join(cells))
            elif kind == "pre":
                block = child.all_text().strip()
                if block:
                    out.append("```\n" + block + "\n```")
                    out.append("")
            elif kind == "blockquote":
                line = _own_text(child)
                if line:
                    out.append("> " + line)
                    out.append("")
            elif kind in ("ul", "ol"):
                walk(child, depth + 2)
                out.append("")
            elif kind in BLOCK_TAGS:
                line = _own_text(child)
                if line:
                    out.append(line)
                    out.append("")
                else:
                    walk(child, depth)
            else:
                walk(child, depth)

    walk(node, indent)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def title_of(root: Node) -> str:
    for node in root.find_all(lambda n: n.tag == "title"):
        text = node.all_text().strip()
        if text:
            return re.sub(r"\s+", " ", text)
    return ""


def links_in(node: Node, *, same_host: Optional[str] = None) -> List[Dict[str, str]]:
    """Every followed link, which is what a crawler needs and a reader does not."""
    found: List[Dict[str, str]] = []
    for node in node.find_all(lambda n: n.tag == "a"):
        href = node.attrs.get("href")
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        if same_host and urllib.parse.urlparse(href).netloc not in ("", same_host):
            continue
        found.append({"href": href, "text": _inline(node)[:120]})
    return found


# ── a small selector engine ───────────────────────────────────────────
def _parse_selector(selector: str) -> List[Dict[str, Any]]:
    """`div.card > a#id` → a list of matchers, left to right."""
    parts = re.split(r"\s+>\s+|\s+", selector.strip())
    matchers: List[Dict[str, Any]] = []
    for part in parts:
        if not part:
            continue
        match = re.fullmatch(r"(?P<tag>[a-zA-Z][\w-]*|\*)?(?P<rest>.*)", part)
        if not match:
            raise ScrapeError(f"selector part not understood: {part!r}")
        entry: Dict[str, Any] = {"tag": (match.group("tag") or "*").lower()}
        rest = match.group("rest") or ""
        for kind, value in re.findall(r"([.#])([\w-]+)", rest):
            entry.setdefault("id" if kind == "#" else "classes", [] )
            if kind == "#":
                entry["id"] = value
            else:
                entry["classes"].append(value)
        leftover = re.sub(r"[.#][\w-]+", "", rest)
        if leftover:
            raise ScrapeError(
                f"selector {part!r} has a part this engine does not support ({leftover!r}); "
                f"it supports tag, #id, .class and descendant/child combinators"
            )
        matchers.append(entry)
    return matchers


def _matches(node: Node, matcher: Dict[str, Any]) -> bool:
    if node.tag != matcher["tag"] and matcher["tag"] != "*":
        return False
    if matcher.get("id") and node.attrs.get("id") != matcher["id"]:
        return False
    if matcher.get("classes") and not set(matcher["classes"]) <= set(node.classes()):
        return False
    return True


def select(root: Node, selector: str) -> List[Node]:
    """All nodes matching a lite selector."""
    matchers = _parse_selector(selector)
    if not matchers:
        return []
    found: List[Node] = []

    def walk(node: Node, index: int) -> None:
        for child in node.children:
            if child.tag == "#text":
                continue
            if _matches(child, matchers[index]):
                if index == len(matchers) - 1:
                    found.append(child)
                else:
                    walk(child, index + 1)
            # A descendant combinator may match further down regardless.
            walk(child, index)

    walk(root, 0)
    return found


# ── fetching ──────────────────────────────────────────────────────────
@dataclass
class Page:
    url: str
    status: int
    title: str = ""
    text: str = ""
    html: str = ""
    bytes_read: int = 0
    elapsed_s: float = 0.0
    links: List[Dict[str, str]] = field(default_factory=list)

    def to_dict(self, *, with_html: bool = False) -> Dict[str, Any]:
        payload = {
            "url": self.url,
            "status": self.status,
            "title": self.title,
            "text": self.text,
            "chars": len(self.text),
            "bytes": self.bytes_read,
            "elapsed_s": round(self.elapsed_s, 3),
            "links": len(self.links),
        }
        if with_html:
            payload["html"] = self.html
        return payload


class Robots:
    """Just enough of RFC 9309 to be polite: `User-agent:` and `Disallow:`."""

    def __init__(self, text: str = "", agent: str = "*") -> None:
        self.rules: List[str] = []
        self.delay: Optional[float] = None
        sections: List[Tuple[str, List[str]]] = []
        current_agents: List[str] = []
        current_rules: List[str] = []
        wanted = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            key, _, value = line.partition(":")
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                if current_rules:
                    sections.append((current_agents[0] if current_agents else "*", current_rules))
                    current_agents, current_rules = [], []
                current_agents.append(value.lower())
                wanted = value.lower() in ("*", agent.lower())
            elif key == "disallow" and wanted:
                if value:
                    current_rules.append(value)
            elif key == "crawl-delay" and wanted:
                try:
                    self.delay = float(value)
                except ValueError:
                    pass
        if current_rules:
            sections.append((current_agents[0] if current_agents else "*", current_rules))
        for _agent, rules in sections:
            self.rules.extend(rules)

    def allows(self, path: str) -> Tuple[bool, str]:
        """`(allowed, the rule that decided it)` — a refusal names its reason."""
        path = path or "/"
        for rule in self.rules:
            if rule == "/":
                return False, "Disallow: /"
            if path.startswith(rule.rstrip("*")):
                return False, f"Disallow: {rule}"
        return True, ""


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener()


def fetch(url: str, *, timeout: float = TIMEOUT, max_bytes: int = MAX_BYTES,
          ignore_robots: bool = False, check_robots: bool = True) -> Page:
    """One request, with a ceiling and a timeout. Returns text, not a browser."""
    if not re.match(r"^https?://", url):
        raise ScrapeError("only http and https are fetched")
    parsed = urllib.parse.urlparse(url)
    started = time.time()

    if check_robots and not ignore_robots:
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        try:
            with _opener().open(
                urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT}),
                timeout=min(timeout, 6.0),
            ) as response:
                policy = Robots(response.read(200_000).decode("utf-8", "replace"))
            allowed, rule = policy.allows(parsed.path or "/")
            if not allowed:
                raise ScrapeError(f"robots.txt says no ({rule}) — pass ignore_robots for a page you own")
            if policy.delay:
                time.sleep(min(policy.delay, 5.0))
        except urllib.error.HTTPError:
            # No robots.txt is an allow, per RFC 9309 §2.3.1.3.
            pass
        except (urllib.error.URLError, OSError):
            # If robots cannot be reached, the page probably cannot either; let
            # the real request produce the useful error.
            pass

    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
    })
    try:
        with _opener().open(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            raw = response.read(max_bytes + 1)
            charset = "utf-8"
            header = response.headers.get("Content-Type", "")
            found = re.search(r"charset=([\w-]+)", header, re.IGNORECASE)
            if found:
                charset = found.group(1)
    except urllib.error.HTTPError as exc:
        raise ScrapeError(f"{exc.code} {exc.reason} from {parsed.netloc}") from exc
    except urllib.error.URLError as exc:
        raise ScrapeError(f"cannot reach {parsed.netloc}: {exc.reason}") from exc

    truncated = len(raw) > max_bytes
    html = raw[:max_bytes].decode(charset, "replace")
    page = Page(url=url, status=status, html=html, bytes_read=len(raw[:max_bytes]),
                elapsed_s=time.time() - started)
    # Say it happened. A page silently cut at 3 MB reads as a page that ended.
    if truncated:
        page.truncated = True  # type: ignore[attr-defined]
    return page


def scrape(url: str, *, selector: str = "", ignore_robots: bool = False,
           include_html: bool = False, timeout: float = TIMEOUT) -> Page:
    """Fetch and read one page."""
    page = fetch(url, timeout=timeout, ignore_robots=ignore_robots)
    root = parse_html(page.html)
    page.title = title_of(root)
    tree = _strip_chrome(parse_html(page.html))
    node = select(tree, selector)[0] if selector else main_content(tree)
    page.text = to_text(node)
    if not include_html:
        # The links are the one thing kept from the markup, because `crawl`
        # needs them and a caller who asked for text did not ask to re-parse a
        # page that is already gone.
        page.links = links_in(tree)
        page.html = ""
    else:
        page.links = links_in(tree)
    return page


def crawl(url: str, *, depth: int = 1, limit: int = 10, delay: float = 1.0,
          same_host: bool = True) -> List[Page]:
    """Breadth-first, one request at a time, never leaving the host.

    The delay is not politeness theatre: ten concurrent requests to one small
    server is a denial of service with extra steps.
    """
    if depth < 0:
        raise ScrapeError("depth cannot be negative")
    host = urllib.parse.urlparse(url).netloc
    seen = {url}
    queue: List[Tuple[str, int]] = [(url, 0)]
    pages: List[Page] = []
    while queue and len(pages) < limit:
        current, level = queue.pop(0)
        try:
            page = scrape(current)
        except ScrapeError as exc:
            pages.append(Page(url=current, status=0, text=f"error: {exc}"))
            continue
        pages.append(page)
        if level >= depth:
            continue
        for link in page.links:
            target = urllib.parse.urljoin(current, link["href"])
            target = urllib.parse.urldefrag(target)[0]
            if same_host and urllib.parse.urlparse(target).netloc != host:
                continue
            if target not in seen and re.match(r"^https?://", target):
                seen.add(target)
                queue.append((target, level + 1))
        if delay and queue:
            time.sleep(delay)
    return pages


def extract_fields(html: str, fields: Dict[str, str]) -> Dict[str, List[str]]:
    """Selector-based extraction — one page, a named set of fields.

    Returns a list per field so a selector matching three items is not silently
    reduced to three different answers for the same field.
    """
    tree = parse_html(html)
    out: Dict[str, List[str]] = {}
    for name, selector in fields.items():
        nodes = select(tree, selector)
        values = []
        for node in nodes:
            value = _inline(node) or node.attrs.get("content") or node.attrs.get("href") or ""
            value = value.strip()
            if value:
                values.append(value)
        out[name] = values
    return out
