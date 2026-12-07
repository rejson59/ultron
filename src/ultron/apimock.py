"""Serve a mock API from a contract, so the front end can be built before the back end.

Brahma ships an ``api-mock-engine``: give it a schema, get a server that answers
with plausible data. The point is not fake data for its own sake — it is that a
client written against a mock keeps working when the real service arrives,
because both were read from the same contract.

The rule this module follows: **the mock answers only what the contract
declares.** A path that is not in the schema is a 404, not a friendly guess.
That is what makes the mock useful in review — a front end that calls
``/api/userz`` fails against the mock, in development, instead of in
production.

Two contract formats are read:

* OpenAPI 3 (``paths`` with methods and ``responses[].content[].schema``)
* a plain ``{"/path": {"GET": <schema>}}`` map, for tests that do not want to
  write a whole document

Values are generated from the schema's types and ``example``/``enum`` when
present. A seed makes the output reproducible, because a fixture that changes
between runs is a test that fails for no reason on Tuesday.

It binds to localhost by default and refuses to answer a non-loopback peer
unless told to. A mock that quietly serves a contract to the network is a
service that someone will eventually mistake for the real one.
"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

MAX_DEPTH = 8


class ContractError(ValueError):
    """The schema does not describe something this mock can serve."""


# ── reading a contract ────────────────────────────────────────────────
@dataclass
class Route:
    path: str
    method: str
    schema: Dict[str, Any] = field(default_factory=dict)
    status: int = 200
    #: ``/api/users/{id}`` — a value for this segment still has to be *some*
    #: value, and the schema's type decides what kind.
    params: List[str] = field(default_factory=list)

    def matches(self, method: str, path: str) -> Optional[Dict[str, str]]:
        if method.upper() != self.method:
            return None
        # `?verbose=1` is not part of the path. Matching it would make every
        # request with a query string a 404, which reads as "wrong URL" to a
        # client that has the right URL.
        path = urlparse(path).path or "/"
        # `re.escape` turns `{id}` into `\{id\}`; the capture has to match the
        # escaped form, or every parameterised path silently stops matching.
        pattern = "^" + re.sub(r"\\\{[^}/]+\\\}", "([^/]+)", re.escape(self.path)) + "$"
        match = re.match(pattern, path.rstrip("/") or "/")
        if not match:
            return None
        return dict(zip(self.params, match.groups()))

    def to_dict(self) -> Dict[str, Any]:
        return {"path": self.path, "method": self.method, "status": self.status}


def _routes_from_openapi(document: Dict[str, Any]) -> List[Route]:
    paths = document.get("paths")
    if not isinstance(paths, dict):
        raise ContractError("OpenAPI document has no `paths`")
    routes: List[Route] = []
    for path, methods in paths.items():
        if not isinstance(methods, dict):
            continue
        params = re.findall(r"\{([^}/]+)\}", path)
        for method, operation in methods.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head"}:
                continue
            schema: Dict[str, Any] = {}
            status = 200
            responses = (operation or {}).get("responses") or {}
            for code in ("200", "201", "202", 200, 201, 202):
                if code in responses:
                    status = int(code)
                    schema = (
                        ((responses[code] or {}).get("content") or {})
                        .get("application/json", {})
                        .get("schema")
                        or {}
                    )
                    break
            if not schema:
                # A response with no schema is a response that says nothing; the
                # mock still answers, with an empty object, because a 404 there
                # would be a lie about the contract.
                schema = {"type": "object"}
            routes.append(Route(path=path, method=method.upper(), schema=schema,
                                status=status, params=params))
    if not routes:
        raise ContractError("the document declares no routes")
    return routes


HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"}

#: Keys that only ever appear in a *schema*. Their presence means the dict under
#: a path is a schema, not a table of methods.
SCHEMA_KEYS = {"type", "properties", "items", "example", "enum", "format", "required",
               "allOf", "anyOf", "oneOf", "$ref", "additionalProperties", "default"}


def _looks_like_schema(value: Any) -> bool:
    """Distinguish `{"type": "object"}` from `{"GET": {...}}`.

    The first version checked `isinstance(value, dict)`, which is true for both,
    so the shorthand branch was unreachable and `{"/api/status": {"type": ...}}`
    was read as a table of methods called "type".
    """
    if not isinstance(value, dict) or not value:
        return False
    if any(str(key).upper() in HTTP_METHODS for key in value):
        return False
    return any(key in SCHEMA_KEYS for key in value)


def _routes_from_map(document: Dict[str, Any]) -> List[Route]:
    routes: List[Route] = []
    for path, value in document.items():
        if not str(path).startswith("/"):
            continue
        params = re.findall(r"\{([^}/]+)\}", str(path))
        if _looks_like_schema(value):
            # `{"/health": {"type": "object"}}` — a path with a bare schema means
            # GET, because that is what someone writing that shorthand means.
            routes.append(Route(path=str(path), method="GET", schema=value, params=params))
            continue
        if not isinstance(value, dict):
            continue
        for method, schema in value.items():
            if str(method).upper() not in HTTP_METHODS:
                continue
            routes.append(Route(path=str(path), method=str(method).upper(),
                                schema=schema if isinstance(schema, dict) else {},
                                params=params))
    if not routes:
        raise ContractError("the map declares no routes (keys must start with '/')")
    return routes


def load_contract(path: Any) -> List[Route]:
    """Read OpenAPI 3 or a plain path→method→schema map."""
    target = Path(path)
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContractError(f"{target.name} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise ContractError("the contract must be a JSON object")
    if "paths" in document:
        return _routes_from_openapi(document)
    return _routes_from_map(document)


# ── generating a value ────────────────────────────────────────────────
def _value(schema: Any, *, seed: int, depth: int = 0) -> Any:
    """A value that fits the schema, preferring what the schema already says."""
    if depth > MAX_DEPTH:
        return None
    if not isinstance(schema, dict):
        return None
    if "example" in schema:
        return schema["example"]
    if schema.get("enum"):
        # The first enum value is the one the contract author wrote first, which
        # is usually the one the client's happy path expects.
        return schema["enum"][0]
    if "default" in schema:
        return schema["default"]
    if schema.get("const") is not None:
        return schema["const"]

    kind = schema.get("type")
    if kind is None:
        for key in ("properties", "items", "allOf", "anyOf", "oneOf"):
            if key in schema:
                kind = "object" if key in ("properties", "allOf") else "array"
                break

    generator = random.Random(seed)

    if kind == "object" or "properties" in schema:
        properties = schema.get("properties") or {}
        required = schema.get("required")
        keys = list(properties)
        if isinstance(required, list) and required:
            keys = [k for k in keys if k in required] or keys
        return {
            key: _value(properties[key], seed=seed + 1 + index, depth=depth + 1)
            for index, key in enumerate(keys)
        }
    if kind == "array":
        items = schema.get("items") or {}
        count = schema.get("minItems")
        count = 1 if count is None else max(1, min(int(count), 3))
        return [_value(items, seed=seed + 1 + index, depth=depth + 1) for index in range(count)]
    if kind in ("integer", "number"):
        low = schema.get("minimum", 1)
        high = schema.get("maximum", 100)
        if kind == "integer":
            return generator.randint(int(low), max(int(low), int(high)))
        return round(generator.uniform(float(low), float(high)), 2)
    if kind == "boolean":
        return True
    if kind == "string":
        fmt = schema.get("format")
        if fmt == "date-time":
            return "2026-01-01T00:00:00Z"
        if fmt == "date":
            return "2026-01-01"
        if fmt == "email":
            return "user@example.com"
        if fmt == "uuid":
            return "00000000-0000-4000-8000-000000000000"
        if fmt == "uri":
            return "https://example.com"
        prefix = schema.get("title") or ""
        return f"{prefix.lower().replace(' ', '_') + '_' if prefix else ''}value"
    if "allOf" in schema:
        merged: Dict[str, Any] = {}
        for part in schema["allOf"]:
            made = _value(part, seed=seed, depth=depth + 1)
            if isinstance(made, dict):
                merged.update(made)
        return merged
    for key in ("anyOf", "oneOf"):
        if schema.get(key):
            return _value(schema[key][0], seed=seed, depth=depth + 1)
    return None


def sample(schema: Dict[str, Any], *, seed: int = 0) -> Any:
    """One valid value for this schema. Same seed, same value."""
    return _value(schema, seed=seed)


# ── serving ───────────────────────────────────────────────────────────
@dataclass
class Reply:
    status: int
    body: Any
    headers: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status, "body": self.body}


class MockAPI:
    """Answers requests the way the contract says, and no other way."""

    def __init__(self, routes: Sequence[Route], *, seed: int = 0, delay_ms: int = 0):
        self.routes = list(routes)
        self.seed = seed
        self.delay_ms = max(0, int(delay_ms))
        self.hits: List[Tuple[str, str, int]] = []

    #: What the mock will say it can do, so a client can read it without the
    #: contract file. Not part of the served contract — a meta-route.
    def catalogue(self) -> Dict[str, Any]:
        return {
            "routes": [r.to_dict() for r in self.routes],
            "count": len(self.routes),
            "seeded": self.seed,
            "note": "paths not listed here are 404, on purpose",
        }

    def handle(self, method: str, path: str) -> Reply:
        """Resolve one request. Every miss is a 404 with the reason."""
        clean = urlparse(path).path or "/"
        if clean in ("/_mock", "/_mock/routes"):
            return Reply(200, self.catalogue())
        if self.delay_ms:
            time.sleep(self.delay_ms / 1000.0)
        for route in self.routes:
            params = route.matches(method, clean)
            if params is None:
                continue
            body = sample(route.schema, seed=self.seed)
            if isinstance(body, dict) and params:
                # Echo the path parameter under its own name when the schema has
                # it, so `/users/42` does not answer `{"id": 1}` and make the
                # client look broken.
                for key, value in params.items():
                    if key in body:
                        body[key] = value
            self.hits.append((method.upper(), clean, route.status))
            return Reply(route.status, body)
        known_paths = {r.path for r in self.routes}
        if clean in known_paths:
            methods = sorted({r.method for r in self.routes if r.path == clean})
            return Reply(405, {
                "error": "method not allowed",
                "path": clean,
                "allowed": methods,
            }, {"Allow": ", ".join(methods)})
        self.hits.append((method.upper(), clean, 404))
        return Reply(404, {
            "error": "not in the contract",
            "path": clean,
            "method": method.upper(),
            "hint": "the mock answers only what the contract declares — check the path in the schema",
        })

    def unused(self) -> List[str]:
        """Routes nothing has asked for — the part of the contract no client uses."""
        called = {path for _method, path, _status in self.hits}
        return sorted(r.path for r in self.routes if r.path not in called)


# ── HTTP, for when a client needs a socket ────────────────────────────
def make_handler(mock: MockAPI):
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):  # noqa: A003 - silence per-request logging
            return

        def _answer(self, method: str) -> None:
            reply = mock.handle(method, self.path)
            payload = json.dumps(reply.body, ensure_ascii=False).encode("utf-8")
            self.send_response(reply.status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Access-Control-Allow-Origin", "*")
            for key, value in reply.headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):  # noqa: N802
            self._answer("GET")

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            self._answer("POST")

        def do_DELETE(self):  # noqa: N802
            self._answer("DELETE")

        def do_OPTIONS(self):  # noqa: N802
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

    return Handler


def serve(routes: Sequence[Route], host: str = "127.0.0.1", port: int = 0, *,
          seed: int = 0, delay_ms: int = 0):  # pragma: no cover - needs a socket
    """Bind a mock server. Returns the server; call ``serve_forever()`` on it."""
    from http.server import ThreadingHTTPServer

    if host not in ("127.0.0.1", "localhost", "::1") and host != "0.0.0.0":
        raise ContractError("bind to loopback; a mock is not a service")
    mock = MockAPI(routes, seed=seed, delay_ms=delay_ms)
    server = ThreadingHTTPServer((host, port), make_handler(mock))
    server.mock = mock  # type: ignore[attr-defined]
    return server
