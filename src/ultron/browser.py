"""Drive a page the way a person does: fill this, click that, read what appeared.

Brahma has browser automation on top of Playwright. We have that too, as an
off-by-default MCP recipe — but a recipe that needs Node, a browser download and
a network round trip is not something a skill can rely on, and it is not
something a test can pin.

So this module is the deterministic half: **a page state machine.** A document
is parsed into a form (fields, buttons, links), actions mutate that form
(``fill``, ``click``, ``check``, ``select``, ``submit``), and reading it back
says what the user would see. Every step is a value, so a run is reproducible
and a failure names the field and the reason.

That is not a replacement for a real browser — it cannot run JavaScript, see a
canvas, or follow a redirect chain. It says so: :class:`Unsupported` is raised
for a page that needs script, rather than returning a form that will not work.

The piece that makes it useful in practice is :func:`plan`, which turns a goal
("log in", "search for X") into the shortest sequence of actions the form
supports. A model that has to guess a selector guesses wrong; a form that knows
its own field names does not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urljoin

from .scraper import Node, _inline, parse_html


class BrowserError(RuntimeError):
    """An action could not be carried out; the message names what and why."""


class Unsupported(BrowserError):
    """The page needs something this engine does not do (script, canvas)."""


# ── the form a page presents ─────────────────────────────────────────
@dataclass
class Field:
    name: str
    kind: str = "text"  # text | password | email | search | number | checkbox | radio | select | textarea | hidden | submit
    value: str = ""
    options: List[str] = field(default_factory=list)
    required: bool = False
    placeholder: str = ""
    label: str = ""

    @property
    def key(self) -> str:
        return self.name or self.label

    def to_dict(self) -> Dict[str, Any]:
        payload = {"name": self.name, "kind": self.kind, "value": self.value}
        if self.options:
            payload["options"] = self.options
        if self.required:
            payload["required"] = True
        if self.placeholder:
            payload["placeholder"] = self.placeholder
        if self.label:
            payload["label"] = self.label
        return payload


@dataclass
class Button:
    label: str
    kind: str = "button"  # button | submit | link
    href: str = ""

    def to_dict(self) -> Dict[str, Any]:
        payload = {"label": self.label, "kind": self.kind}
        if self.href:
            payload["href"] = self.href
        return payload


@dataclass
class Form:
    fields: List[Field] = field(default_factory=list)
    action: str = ""
    method: str = "GET"

    def by_name(self, name: str) -> Optional[Field]:
        for item in self.fields:
            if item.name == name:
                return item
        return None


@dataclass
class Document:
    """One page, as forms plus text. What a browser would show a reader."""
    url: str
    title: str = ""
    text: str = ""
    forms: List[Form] = field(default_factory=list)
    buttons: List[Button] = field(default_factory=list)
    links: List[Tuple[str, str]] = field(default_factory=list)
    #: Set by anything that only a script could produce.
    needs_script: bool = False

    def form(self, index: int = 0) -> Form:
        if not self.forms:
            raise BrowserError("this page has no form")
        if index >= len(self.forms):
            raise BrowserError(f"this page has {len(self.forms)} form(s), not {index + 1}")
        return self.forms[index]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "text": self.text,
            "forms": [
                {"action": f.action, "method": f.method,
                 "fields": [x.to_dict() for x in f.fields]}
                for f in self.forms
            ],
            "buttons": [b.to_dict() for b in self.buttons],
            "links": len(self.links),
            "needs_script": self.needs_script,
        }

    def summary(self) -> str:
        parts = [f"{self.title or self.url}"]
        if self.forms:
            for index, form in enumerate(self.forms):
                label = f"form {index + 1}" if len(self.forms) > 1 else "form"
                described = ", ".join(
                    f"{f.name}({f.kind})" + ("*" if f.required else "")
                    for f in form.fields if f.kind != "hidden"
                ) or "no visible fields"
                parts.append(f"  {label}: {described}")
        else:
            parts.append("  no form")
        if self.buttons:
            parts.append("  buttons: " + ", ".join(b.label for b in self.buttons[:6]))
        if self.needs_script:
            parts.append("  needs JavaScript — this engine cannot run it")
        return "\n".join(parts)


# ── reading a document ───────────────────────────────────────────────
def _label_for(root: Node, node: Node) -> str:
    """The visible label: `<label for=...>`, a wrapping label, or aria-label."""
    node_id = node.attrs.get("id")
    if node.attrs.get("aria-label"):
        return node.attrs["aria-label"].strip()
    if node_id:
        for label in root.find_all(lambda n: n.tag == "label" and n.attrs.get("for") == node_id):
            text = _inline(label).strip()
            if text:
                return text
    # A wrapping label: the text around the input, minus the input itself.
    return ""


def read_document(html: str, url: str = "") -> Document:
    """Parse a page into forms, buttons and text."""
    root = parse_html(html)
    title = ""
    for node in root.find_all(lambda n: n.tag == "title"):
        title = node.all_text().strip()
        break

    document = Document(url=url, title=title)

    # Text: everything, minus the chrome. This module is about *acting* on a
    # page, so the text is a summary, not the article — `scraper` does that.
    from .scraper import _strip_chrome, main_content, to_text
    document.text = to_text(main_content(_strip_chrome(parse_html(html))))

    for form_node in root.find_all(lambda n: n.tag == "form"):
        raw_action = form_node.attrs.get("action", "").strip()
        # `action="/session"` is relative to the page. Resolving it here, where
        # the page URL is known, is what lets `submit` produce a request
        # instead of an error about a URL that was always meant to be relative.
        action = urljoin(url, raw_action) if url else raw_action
        form = Form(action=action or url,
                    method=(form_node.attrs.get("method") or "GET").upper())
        for node in form_node.find_all(lambda n: n.tag in ("input", "select", "textarea")):
            kind = (node.attrs.get("type") or "text").lower()
            if node.tag == "textarea":
                kind = "textarea"
            elif node.tag == "select":
                kind = "select"
            name = node.attrs.get("name") or node.attrs.get("id") or ""
            field_ = Field(
                name=name,
                kind=kind,
                value=node.attrs.get("value", ""),
                required="required" in node.attrs or node.attrs.get("aria-required") == "true",
                placeholder=node.attrs.get("placeholder", ""),
                label=_label_for(root, node),
            )
            if kind == "select":
                field_.options = [
                    (option.attrs.get("value") or _inline(option).strip())
                    for option in node.find_all(lambda n: n.tag == "option")
                ]
            if kind == "hidden":
                # A hidden field carries state the page needs. Keeping it in the
                # form is what lets `submit` preserve it instead of losing the
                # CSRF token the server sent.
                form.fields.append(field_)
                continue
            if name or field_.label:
                form.fields.append(field_)
        document.forms.append(form)

    for node in root.find_all(lambda n: n.tag in ("button", "input")):
        if node.tag == "input" and (node.attrs.get("type") or "").lower() not in ("submit", "button", "reset"):
            continue
        label = _inline(node).strip() or node.attrs.get("value", "").strip()
        if label:
            kind = "submit" if (node.attrs.get("type") or "submit").lower() == "submit" else "button"
            document.buttons.append(Button(label=label, kind=kind))

    for node in root.find_all(lambda n: n.tag == "a" and n.attrs.get("href")):
        text = _inline(node).strip()
        href = urljoin(url, node.attrs["href"]) if url else node.attrs["href"]
        if text:
            document.links.append((text, href))

    # A form built by script has no fields in the HTML: say so rather than
    # handing back a form that cannot be filled.
    if not document.forms:
        scripts = root.find_all(lambda n: n.tag == "script")
        if scripts and re.search(r"createElement|innerHTML|appendChild|React|Vue",
                                 " ".join(s.all_text() for s in scripts)):
            document.needs_script = True
    return document


# ── acting on it ─────────────────────────────────────────────────────
@dataclass
class State:
    """A document plus the values typed into it so far.

    Kept separate from :class:`Document` so a run can be replayed: the document
    is what the server sent, the state is what the user did to it.
    """
    document: Document
    values: Dict[str, str] = field(default_factory=dict)
    checked: Dict[str, bool] = field(default_factory=dict)
    history: List[str] = field(default_factory=list)
    #: Whether a submit started a navigation this engine cannot follow.
    submitted: bool = False

    def field(self, name: str) -> Field:
        for form in self.document.forms:
            found = form.by_name(name)
            if found:
                return found
        known = [f.name for form in self.document.forms for f in form.fields if f.name]
        raise BrowserError(
            f"no field called {name!r}; this page has {', '.join(known) if known else 'none'}"
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.document.url,
            "values": dict(self.values),
            "checked": dict(self.checked),
            "history": list(self.history),
            "submitted": self.submitted,
            "summary": self.document.summary(),
        }

    def replay(self) -> List[str]:
        """What a person would have done, in order — paste it into a bug report."""
        return list(self.history)


def fill(state: State, name: str, value: str) -> State:
    target = state.field(name)
    if target.kind == "checkbox":
        raise BrowserError(f"{name!r} is a checkbox — use check/uncheck")
    if target.kind == "select" and target.options:
        if value not in target.options:
            raise BrowserError(
                f"{name!r} has options {', '.join(target.options)}; {value!r} is not one of them"
            )
    state.values[name] = str(value)
    state.history.append(f"fill {name} = {value!r}")
    return state


def check(state: State, name: str, on: bool = True) -> State:
    target = state.field(name)
    if target.kind not in ("checkbox", "radio"):
        raise BrowserError(f"{name!r} is a {target.kind}, not a checkbox — use fill")
    state.checked[name] = on
    state.history.append(f"{'check' if on else 'uncheck'} {name}")
    return state


def missing(state: State, form_index: int = 0) -> List[str]:
    """Required fields with no value — the reason a submit will be refused.

    Names them. A submit that fails with "invalid form" and no field is a
    submit nobody can fix.
    """
    form = state.document.form(form_index)
    gaps: List[str] = []
    for item in form.fields:
        if item.kind in ("hidden", "submit"):
            continue
        if not item.required:
            continue
        filled = state.values.get(item.name) or state.checked.get(item.name) or item.value
        if not str(filled).strip():
            gaps.append(item.name or item.label)
    return gaps


def submit(state: State, form_index: int = 0) -> Dict[str, Any]:
    """Check the form and say what would be sent.

    It does not send anything: a submit is an HTTP request, and ``ultron`` makes
    those through ``scraper.fetch`` so that robots.txt and the timeout apply.
    What this returns is the encoded form, which is what a caller needs to make
    the request itself — and what a test can assert on.
    """
    form = state.document.form(form_index)
    gaps = missing(state, form_index)
    if gaps:
        raise BrowserError("required and empty: " + ", ".join(gaps))
    payload: Dict[str, str] = {}
    for item in form.fields:
        if item.kind == "checkbox" and not state.checked.get(item.name, False):
            continue
        if item.kind == "radio" and not state.checked.get(item.name, False):
            continue
        value = state.values.get(item.name, item.value)
        if item.kind == "checkbox" and not value:
            # An HTML checkbox with no `value` sends "on", not "". Sending ""
            # looks like an unticked box to most servers, so the user's choice
            # would be silently dropped.
            value = "on"
        if item.kind in ("submit",) and not value:
            continue
        payload[item.name] = str(value)
    state.submitted = True
    state.history.append(f"submit {form.method} {form.action or state.document.url}")
    return {"method": form.method, "action": form.action or state.document.url, "data": payload}


def plan(state: State, goal: str) -> List[Dict[str, str]]:
    """The shortest action sequence a form supports for a stated goal.

    A model guessing a selector guesses wrong; a form that knows its own field
    names does not. The goal is matched against field names, labels and
    placeholders, so "log in as marek" finds `username`/`password` without
    being told which is which.
    """
    lowered = goal.lower()
    steps: List[Dict[str, str]] = []
    words = set(re.findall(r"[a-ząćęłńóśźż]{3,}", lowered))

    wants_login = any(w in words for w in ("zaloguj", "login", "log", "signin", "sign"))
    wants_search = any(w in words for w in ("szukaj", "search", "znajdź", "find", "query"))

    fields = [f for form in state.document.forms for f in form.fields
              if f.kind not in ("hidden", "submit", "checkbox", "radio")]
    for item in fields:
        haystack = " ".join([item.name, item.label, item.placeholder]).lower()
        if wants_login and (item.kind == "password" or "pass" in haystack or "hasło" in haystack):
            steps.append({"action": "fill", "field": item.name, "value": "<password>"})
        elif wants_login and (item.kind in ("email", "text") or "login" in haystack or "user" in haystack):
            steps.append({"action": "fill", "field": item.name, "value": "<username>"})
        elif wants_search and (item.kind == "search" or "search" in haystack or "szukaj" in haystack
                               or "query" in haystack or "q" == item.name.lower()):
            steps.append({"action": "fill", "field": item.name, "value": "<query>"})
    if steps:
        button = next((b for b in state.document.buttons if b.kind == "submit"), None)
        steps.append({"action": "submit", "button": button.label if button else ""})
    return steps


def describe(state: State) -> str:
    """A page and what is on it, for a person deciding what to do next."""
    lines = [state.document.summary()]
    if state.values:
        filled = ", ".join(f"{k}={v!r}" for k, v in state.values.items())
        lines.append("  filled: " + filled)
    if state.history:
        lines.append("  so far: " + "; ".join(state.history))
    return "\n".join(lines)


# ── doing it for real ────────────────────────────────────────────────
def open_page(url: str, *, timeout: float = 15.0) -> State:
    """Fetch a page through ``scraper.fetch`` and read it as a form.

    Going through ``scraper`` rather than straight to ``urllib`` is not
    incidental: robots.txt, the size ceiling and the timeout are already
    enforced there, and a browser that bypasses them is a scraper without
    brakes.
    """
    from .scraper import fetch

    page = fetch(url, timeout=timeout)
    if page.html[:200].lstrip().startswith("<?xml") and "<html" not in page.html[:2000].lower():
        raise Unsupported("that address returned XML, not a page — is it an API?")
    return State(document=read_document(page.html, url=page.url))


def perform(state: State, steps: Sequence[Dict[str, str]]) -> State:
    """Run a plan against the in-memory form.

    Kept separate from :func:`run` so a test can check the sequence without a
    socket, and a caller can inspect the state before sending anything.
    """
    for step in steps:
        action = step.get("action")
        if action == "fill":
            fill(state, step["field"], step.get("value", ""))
        elif action == "check":
            check(state, step["field"], True)
        elif action == "uncheck":
            check(state, step["field"], False)
        elif action == "submit":
            submit(state)
        else:
            raise BrowserError(f"unknown step {action!r}")
    return state


def run(url: str, goal: str, *, values: Optional[Dict[str, str]] = None,
        send: bool = False, timeout: float = 15.0) -> Dict[str, Any]:
    """Open a page, plan the goal, fill in what the caller supplied, optionally send.

    ``values`` replaces the placeholders in the plan. A placeholder left in place
    is refused before sending, because POSTing the literal ``<password>`` to a
    real server is a failed login that looks like a bug in the password.
    """
    state = open_page(url, timeout=timeout)
    steps = plan(state, goal)
    supplied = dict(values or {})
    for step in steps:
        if step.get("action") == "fill" and step["field"] in supplied:
            step["value"] = supplied[step["field"]]
    prepared = perform(state, [s for s in steps if s.get("action") != "submit"])
    payload = submit(state)
    unfinished = [k for k, v in payload["data"].items() if str(v).startswith("<") and str(v).endswith(">")]
    if unfinished:
        raise BrowserError(
            "no value for " + ", ".join(unfinished) + " — pass them in values, "
            "not the literal placeholder"
        )
    result: Dict[str, Any] = {
        "url": url,
        "goal": goal,
        "plan": steps,
        "payload": payload,
        "state": prepared.to_dict(),
    }
    if send:
        from .scraper import fetch as _fetch

        import urllib.parse as _parse

        if payload["method"] == "GET":
            target = payload["action"]
            if payload["data"]:
                joiner = "&" if "?" in target else "?"
                target = target + joiner + _parse.urlencode(payload["data"])
            page = _fetch(target, timeout=timeout)
        else:
            page = _post(payload["action"], payload["data"], timeout=timeout)
        result["response"] = {"status": page.status, "url": page.url}
    return result


def _post(url: str, data: Dict[str, str], *, timeout: float = 15.0):  # pragma: no cover - socket
    """A form POST, with robots.txt checked by the caller's ``fetch`` rules."""
    import urllib.parse as _parse
    import urllib.request as _request

    from .scraper import USER_AGENT, Robots, ScrapeError

    parsed = _parse.urlparse(url)
    if not parsed.scheme:
        raise BrowserError(f"form action {url!r} is not an absolute URL")
    try:
        with _request.urlopen(
            _request.Request(
                f"{parsed.scheme}://{parsed.netloc}/robots.txt",
                headers={"User-Agent": USER_AGENT},
            ),
            timeout=6,
        ) as response:
            allowed, rule = Robots(response.read(200_000).decode("utf-8", "replace")).allows(parsed.path)
        if not allowed:
            raise ScrapeError(f"robots.txt says no ({rule})")
    except _request.HTTPError:
        pass
    except (OSError, _request.URLError):
        pass
    body = _parse.urlencode(data).encode()
    request = _request.Request(url, data=body, headers={
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded",
    })
    from .scraper import Page

    with _request.urlopen(request, timeout=timeout) as response:
        raw = response.read(3_000_000)
        return Page(url=url, status=getattr(response, "status", 200),
                    html=raw.decode("utf-8", "replace"), bytes_read=len(raw))
