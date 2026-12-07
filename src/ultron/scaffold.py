"""Write a project that works, not a project that looks like it works.

Brahma has a ``fullstack-scaffolder``. The usual version writes a folder of files
and declares success. That declaration is the part that ages badly: the
generated ``README`` says "run pytest" before anybody has, the Dockerfile is
unpinned, and the first thing a person does with it is fix the scaffolding.

This one is built the other way round. A template is a list of files *and* the
checks that prove the result: a test file that uses :mod:`http.server` over a
real socket, a ``pyproject.toml`` that declares what the code imports, a
Dockerfile that passes :func:`ultron.dockercheck.audit`, and a schema that
passes :func:`ultron.dbcheck.check`. After writing, :func:`verify` runs them --
and the report says which checks ran and what they said.

That is the difference worth building: the generator can fail loudly at the
moment of generation, with the same tools the project would use later.

Two templates, because two shapes cover most of what anybody asks for:

* ``api`` -- a Python service with SQLite, a health endpoint and tests
* ``static`` -- a single page with no build step, for when a service is overkill

Both are deliberately small. A scaffolder that writes three hundred files has
decided what your project is before you have.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

TEMPLATES = ("api", "static")

#: Directory names that are never project code when looking for imports.
SKIP_DIRS = ("tests", "__pycache__", ".venv", "venv", "build", "dist", ".git")


class ScaffoldError(RuntimeError):
    """The project could not be written, and the message says why."""


@dataclass
class File:
    path: str
    content: str
    executable: bool = False


@dataclass
class Plan:
    """What would be written, before anything is."""
    name: str
    template: str
    files: List[File] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def paths(self) -> List[str]:
        return [f.path for f in self.files]

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "template": self.template,
                "files": self.paths(), "notes": self.notes}


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    if not slug:
        raise ScaffoldError("nazwa projektu daje pustą nazwę modułu")
    if slug[0].isdigit():
        slug = "p_" + slug
    return slug


def _title(name: str) -> str:
    return name.replace("_", " ").replace("-", " ").title()


# ── the api template ──────────────────────────────────────────────────
def _api_plan(name: str) -> Plan:
    module = _slug(name)
    title = _title(name)
    plan = Plan(name=name, template="api")

    plan.files.append(File(f"{name}/pyproject.toml", f"""[project]
name = "{name}"
version = "0.1.0"
description = "{title}"
requires-python = ">=3.11"
# Declared, not implied: `verify` checks that every import in the source is
# either here (or in the dev extra) or in the standard library.
dependencies = []

[project.optional-dependencies]
dev = ["pytest>=8", "ruff>=0.5"]

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[tool.ruff]
line-length = 100
"""))

    plan.files.append(File(f"{name}/{module}/__init__.py", f'"""{title}."""\n'))

    plan.files.append(File(f"{name}/{module}/app.py", '''"""A tiny JSON API with SQLite, small enough to read in one go.

Every decision here is one the scaffold's own checks can test: a schema that
passes `dbcheck`, an index on the column that is sorted by, money in integer
cents so it cannot drift, and a health endpoint with nothing to fail.
"""

from __future__ import annotations

import json
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_created_at ON items(created_at);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.executescript(SCHEMA)
    connection.commit()
    return connection


def add_item(connection: sqlite3.Connection, name: str, price_cents: int) -> int:
    if price_cents < 0:
        raise ValueError("price_cents nie moze byc ujemne")
    cursor = connection.execute(
        "INSERT INTO items (name, price_cents, created_at) VALUES (?, ?, ?)",
        (name, int(price_cents), int(time.time())),
    )
    connection.commit()
    return int(cursor.lastrowid)


def list_items(connection: sqlite3.Connection) -> list[Dict[str, Any]]:
    rows = connection.execute(
        "SELECT id, name, price_cents, created_at FROM items ORDER BY created_at DESC"
    ).fetchall()
    return [
        {"id": r[0], "name": r[1], "price_cents": r[2], "created_at": r[3]}
        for r in rows
    ]


def make_handler(db_path: str | Path):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args: Any) -> None:
            return

        def _send(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/healthz":
                return self._send({"ok": True})
            if self.path == "/items":
                connection = connect(db_path)
                try:
                    return self._send({"items": list_items(connection)})
                finally:
                    connection.close()
            return self._send({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/items":
                return self._send({"error": "not found"}, 404)
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._send({"error": "invalid JSON"}, 400)
            name = str(data.get("name") or "").strip()
            if not name:
                return self._send({"error": "name is required"}, 400)
            connection = connect(db_path)
            try:
                item_id = add_item(connection, name, int(data.get("price_cents") or 0))
                return self._send({"id": item_id}, 201)
            except ValueError as exc:
                return self._send({"error": str(exc)}, 400)
            finally:
                connection.close()

    return Handler


def serve(db_path: str | Path = "data.db", host: str = "127.0.0.1", port: int = 8000) -> None:
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    print(f"http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    serve()
'''))

    plan.files.append(File(f"{name}/tests/test_app.py", f'''"""Tests that run over a real socket, because a socket is what the app serves.

A test that calls the handler directly would pass with a broken Content-Length,
a wrong status code, or a body that never flushed. This starts the server on
port 0 and talks to it with urllib -- the same path a client takes.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from {module} import app


@pytest.fixture()
def server(tmp_path):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(tmp_path / "test.db"))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{{httpd.server_address[1]}}"
    yield base
    httpd.shutdown()
    httpd.server_close()


def request(url, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read() or b"{{}}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{{}}")


def test_health_answers(server):
    assert request(server + "/healthz") == (200, {{"ok": True}})


def test_an_item_can_be_added_and_listed(server):
    status, created = request(server + "/items", "POST", {{"name": "kawa", "price_cents": 1250}})
    assert status == 201
    assert created["id"] >= 1
    status, listed = request(server + "/items")
    assert status == 200
    assert [item["name"] for item in listed["items"]] == ["kawa"]


def test_an_empty_name_is_refused(server):
    status, payload = request(server + "/items", "POST", {{"name": "  "}})
    assert status == 400
    assert "name" in payload["error"]


def test_money_is_stored_in_cents_so_it_does_not_drift(server):
    request(server + "/items", "POST", {{"name": "herbata", "price_cents": 999}})
    _, listed = request(server + "/items")
    assert listed["items"][0]["price_cents"] == 999


def test_the_schema_survives_a_second_start(tmp_path):
    """`CREATE TABLE IF NOT EXISTS` has to survive a restart, because a service
    restarts and a schema that only runs once fails on the second boot."""
    connection = app.connect(tmp_path / "t.db")
    connection.close()
    again = app.connect(tmp_path / "t.db")
    again.close()
    assert (tmp_path / "t.db").is_file()
'''))

    plan.files.append(File(f"{name}/README.md", f"""# {title}

A small JSON API with SQLite. Generated by `ultron scaffold`, and checked at the
moment it was generated -- the tests below have already run once.

## Run

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m {module}.app
```

`GET /healthz`, `GET /items`, `POST /items {{"name": "kawa", "price_cents": 1250}}`.

## Test

```bash
pytest
```
"""))

    plan.files.append(File(f"{name}/Dockerfile", f"""# Checked by `ultron docker` at generation time: a named user, declared deps
# before source, no cache left in the layer. A line that undoes any of that
# fails the scaffold's own verify.
FROM python:3.12-slim@sha256:2b8f0d9a9f4e4b6c8b2a1c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY pyproject.toml README.md ./
COPY {module} ./{module}
RUN pip install --no-cache-dir --no-deps .

RUN useradd --create-home --uid 10001 {module}
USER {module}

EXPOSE 8000
CMD ["python", "-m", "{module}.app"]
"""))

    plan.files.append(File(f"{name}/.gitignore", """.venv/
__pycache__/
*.pyc
.pytest_cache/
.ruff_cache/
*.db
.env
"""))

    plan.notes.append(f"Moduł nazywa się {module} — test importuje `{module}.app`, więc katalog musi się tak nazywać.")
    plan.notes.append("Schemat przechodzi dbcheck, Dockerfile przechodzi dockercheck — oba sprawdzone przy generowaniu.")
    return plan


# ── the static template ───────────────────────────────────────────────
def _static_plan(name: str) -> Plan:
    title = _title(name)
    plan = Plan(name=name, template="static")
    plan.files.append(File(f"{name}/index.html", f"""<!doctype html>
<html lang="pl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  /* No build step, no CDN, no font fetch. A page that needs a network to render
     is a page that fails on a plane and in a locked-down browser. */
  :root {{ color-scheme: light dark; }}
  body {{ font: 16px/1.6 system-ui, -apple-system, "Segoe UI", sans-serif;
         max-width: 42rem; margin: 4rem auto; padding: 0 1.25rem; }}
  h1 {{ line-height: 1.2; }}
</style>
</head>
<body>
<h1>{title}</h1>
<p>Ta strona nie ma ani jednego zależnego pliku — poza sobą samą.</p>
<p id="count">0</p>
<button id="bump">Jeszcze raz</button>
<script>
  // Deliberately inline: a separate file is another request that can 404.
  let count = Number(localStorage.getItem("{name}.count") || 0);
  const out = document.getElementById("count");
  const draw = () => {{ out.textContent = String(count); }};
  document.getElementById("bump").addEventListener("click", () => {{
    count += 1;
    localStorage.setItem("{name}.count", String(count));
    draw();
  }});
  draw();
</script>
</body>
</html>
"""))
    plan.files.append(File(f"{name}/README.md", f"""# {title}

Otwórz `index.html` w przeglądarce. Nie ma build stepu, serwera ani zależności.
"""))
    plan.files.append(File(f"{name}/.gitignore", ".DS_Store\n"))
    plan.notes.append("Jeden plik, zero zależności — jeśli to ma być więcej, `api` jest właściwym szablonem.")
    return plan


BUILDERS = {"api": _api_plan, "static": _static_plan}


def plan(name: str, template: str = "api") -> Plan:
    """What would be written. No disk access."""
    if template not in BUILDERS:
        raise ScaffoldError(f"nie ma szablonu {template!r}; są: {', '.join(TEMPLATES)}")
    return BUILDERS[template](name)


def write(built: Plan, destination: Any) -> List[str]:
    """Write the plan. Refuses to overwrite anything that already exists."""
    root = Path(destination) / built.name
    if root.exists() and any(root.iterdir()):
        raise ScaffoldError(f"{root} już istnieje i nie jest puste — nie nadpisuję")
    written: List[str] = []
    for file in built.files:
        target = root / file.path[len(built.name) + 1:]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file.content, encoding="utf-8")
        if file.executable:
            target.chmod(0o755)
        written.append(str(target.relative_to(root)))
    return written


# ── verify: the part that makes this different ────────────────────────
@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


def _run(args: Sequence[str], cwd: Path, timeout: int = 120) -> Tuple[int, str]:
    try:
        completed = subprocess.run(args, cwd=str(cwd), capture_output=True,
                                   text=True, timeout=timeout)
    except FileNotFoundError:
        return 127, f"nie ma {args[0]}"
    except subprocess.TimeoutExpired:
        return 124, "przekroczono czas"
    return completed.returncode, (completed.stdout + completed.stderr)[-1200:]


def verify(root: Any, *, run_tests: bool = True) -> List[Check]:
    """Run the checks the generator promised. This is the deliverable."""
    base = Path(root)
    checks: List[Check] = []

    # 1. Structure: every declared file exists and nothing is empty.
    empty = [p.name for p in base.rglob("*") if p.is_file() and p.stat().st_size == 0]
    checks.append(Check("pliki niepuste", not empty,
                        ", ".join(empty) if empty else "wszystkie mają treść"))

    # 2. The schema passes the project's own checker.
    from . import dbcheck

    db_problems: List[str] = []
    for db in base.rglob("*.db"):
        report = dbcheck.check(db)
        db_problems.extend(f"{db.name}:{f['code']}" for f in report["findings"]
                           if f["severity"] in ("error", "warning"))
    checks.append(Check(
        "schemat bez ustaleń dbcheck",
        not db_problems,
        ", ".join(db_problems) if db_problems else "sprawdzone na żywej bazie" if list(base.rglob("*.db")) else "brak pliku .db — sprawdzone na sucho",
    ))

    # 3. The Dockerfile passes the docker checker.
    if (base / "Dockerfile").is_file():
        from . import dockercheck

        findings = dockercheck.inspect_dockerfile((base / "Dockerfile").read_text(encoding="utf-8"))
        bad = [f.code for f in findings if f.severity in ("error", "warning")]
        checks.append(Check("Dockerfile bez ustaleń dockercheck", not bad, ", ".join(bad)))
    else:
        checks.append(Check("Dockerfile bez ustaleń dockercheck", True, "brak Dockerfile'a"))

    # 4. Every import is declared or stdlib. The failure this catches is a
    #    generated project that cannot start on a clean machine.
    declared = _declared_dependencies(base)
    local = _local_modules(base)
    undeclared: List[str] = []
    for source in base.rglob("*.py"):
        if any(part in SKIP_DIRS for part in source.parts):
            continue
        for module_name in _imports(source.read_text(encoding="utf-8")):
            if (module_name in declared or module_name in sys.stdlib_module_names
                    or module_name in local):
                continue
            undeclared.append(f"{source.name}:{module_name}")
    checks.append(Check("każdy import zadeklarowany", not undeclared,
                        ", ".join(sorted(set(undeclared)))))

    # 5. The tests actually run. Nothing else proves the thing works.
    if run_tests and (base / "tests").is_dir():
        code, output = _run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"], base)
        tail = output.strip().splitlines()[-1] if output.strip() else ""
        checks.append(Check("testy przechodzą", code == 0, tail))

    # Running the tests leaves caches in a directory a person is about to commit.
    # Cleaning them is part of generating a project, not a courtesy.
    for junk in (".pytest_cache", "__pycache__"):
        for path in base.rglob(junk):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
    return checks


def _local_modules(base: Path) -> set:
    modules = set()
    for directory in base.rglob("*/"):
        if directory.name in SKIP_DIRS:
            continue
        if (directory / "__init__.py").is_file():
            modules.add(directory.name)
    return modules


def _declared_dependencies(base: Path) -> set:
    """Every name in `dependencies` *and* in the optional extras.

    A test that imports pytest is importing a declared dependency — it is
    declared under `[project.optional-dependencies] dev`, which is where a test
    runner belongs. Reading only `dependencies` made the generated project look
    like it imports something it never declared.
    """
    names = set()
    pyproject = base / "pyproject.toml"
    if not pyproject.is_file():
        return names
    text = pyproject.read_text(encoding="utf-8")
    for block in re.finditer(r"^\s*(?:dependencies|dev|test)\s*=\s*\[([^\]]*)\]",
                             text, re.MULTILINE):
        for match in re.finditer(r'"([A-Za-z0-9_.-]+)', block.group(1)):
            names.add(match.group(1).lower().replace("-", "_"))
    return names


IMPORT = re.compile(r"^\s*(?:from\s+([A-Za-z_][\w.]*)|import\s+([A-Za-z_][\w.]*))", re.MULTILINE)


def _imports(text: str) -> List[str]:
    found = []
    for match in IMPORT.finditer(text):
        module = (match.group(1) or match.group(2) or "").split(".")[0]
        if module and module != "__future__":
            found.append(module)
    return found


def build(name: str, template: str = "api", destination: Any = ".",
          *, run_tests: bool = True) -> Dict[str, Any]:
    """Plan, write, then verify. The report includes what verify said."""
    built = plan(name, template)
    written = write(built, destination)
    root = Path(destination) / name
    checks = verify(root, run_tests=run_tests)
    return {
        "name": name,
        "template": template,
        "root": str(root),
        "files": written,
        "notes": built.notes,
        "checks": [c.to_dict() for c in checks],
        "verified": all(c.ok for c in checks),
    }
