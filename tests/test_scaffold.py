"""A scaffolder is judged by the project it produces, not the files it writes.

So most of this file builds a project and then asks the project's own tools
whether it is any good: do the tests run, does the schema pass `dbcheck`, does
the Dockerfile pass `dockercheck`, is every import declared. A generator whose
output fails its own checks hands you a problem instead of a start.
"""

from __future__ import annotations

import sys

import pytest

from ultron import scaffold


@pytest.fixture()
def built(tmp_path):
    return scaffold.build("demo_shop", "api", tmp_path)


# ── planning without writing ──────────────────────────────────────────
def test_a_plan_touches_no_disk(tmp_path):
    """`plan` answers 'what would you write' without writing. It is what a
    person reads before agreeing."""
    planned = scaffold.plan("napis", "api")
    assert planned.files
    assert not (tmp_path / "napis").exists()


def test_the_plan_names_every_file_it_will_write(tmp_path):
    scaffold.build("demo", "api", tmp_path)
    for path in scaffold.plan("demo", "api").paths():
        assert (tmp_path / path).is_file(), path


def test_an_unknown_template_is_refused_with_the_list_of_real_ones():
    with pytest.raises(scaffold.ScaffoldError) as caught:
        scaffold.plan("x", "django")
    assert "api" in str(caught.value) and "static" in str(caught.value)


def test_a_name_becomes_a_valid_module_name():
    """`Moja Firma!` cannot be a Python package; the slug can."""
    planned = scaffold.plan("Moja Firma!", "api")
    assert any(path.endswith("moja_firma/app.py") for path in planned.paths())


def test_a_name_starting_with_a_digit_gets_a_prefix():
    assert scaffold._slug("3d-printer") == "p_3d_printer"


def test_a_name_with_nothing_usable_in_it_is_refused():
    with pytest.raises(scaffold.ScaffoldError):
        scaffold._slug("!!!")


# ── the generated project actually works ──────────────────────────────
def test_the_generated_project_passes_its_own_verification(built):
    """The whole design in one assertion: the generator ran the checks and they
    passed. `verified` is not a claim, it is the result of `verify`."""
    assert built["verified"] is True, built["checks"]


def test_the_generated_tests_really_ran(built):
    """Not 'the tests exist' -- 'the tests passed'. A generated test file that
    has never been executed is a guess about what the code does."""
    check = next(c for c in built["checks"] if c["name"] == "testy przechodzą")
    assert check["ok"] is True
    assert "passed" in check["detail"]


def test_the_generated_schema_passes_the_database_checker(tmp_path):
    scaffold.build("shop", "api", tmp_path)
    sys.path.insert(0, str(tmp_path / "shop"))
    from shop import app

    connection = app.connect(tmp_path / "shop" / "gen.db")
    connection.close()

    from ultron import dbcheck

    report = dbcheck.check(tmp_path / "shop" / "gen.db")
    assert [f for f in report["findings"] if f["severity"] in ("error", "warning")] == []


def test_the_generated_dockerfile_passes_the_docker_checker(tmp_path):
    scaffold.build("shop", "api", tmp_path)
    from ultron import dockercheck

    text = (tmp_path / "shop" / "Dockerfile").read_text(encoding="utf-8")
    findings = dockercheck.inspect_dockerfile(text)
    assert [f for f in findings if f.severity in ("error", "warning")] == []


def test_the_generated_dockerfile_does_not_run_as_root(tmp_path):
    """`USER` is the difference between a container that owns its files and one
    that leaves root-owned files on the host."""
    scaffold.build("shop", "api", tmp_path)
    text = (tmp_path / "shop" / "Dockerfile").read_text(encoding="utf-8")
    after = text.split("USER ", 1)[1].split("\n")[0].strip()
    assert after and after != "root"


def test_the_generated_app_serves_over_a_real_socket(tmp_path):
    """End to end: import the module the scaffold wrote and talk to it."""
    import json
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    scaffold.build("live", "api", tmp_path)
    sys.path.insert(0, str(tmp_path / "live"))
    from live import app

    server = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(tmp_path / "live.db"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/healthz", timeout=5) as response:
            assert json.loads(response.read()) == {"ok": True}
        request = urllib.request.Request(
            base + "/items", method="POST",
            data=json.dumps({"name": "kawa", "price_cents": 1250}).encode())
        request.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.status == 201
    finally:
        server.shutdown()
        server.server_close()


# ── what it refuses ───────────────────────────────────────────────────
def test_it_refuses_to_overwrite_an_existing_project(tmp_path):
    (tmp_path / "taken").mkdir()
    (tmp_path / "taken" / "mine.txt").write_text("keep me", encoding="utf-8")
    with pytest.raises(scaffold.ScaffoldError) as caught:
        scaffold.build("taken", "api", tmp_path)
    assert "nie nadpisuję" in str(caught.value)
    assert (tmp_path / "taken" / "mine.txt").read_text(encoding="utf-8") == "keep me"


def test_an_empty_existing_directory_is_fine(tmp_path):
    (tmp_path / "fresh").mkdir()
    assert scaffold.build("fresh", "static", tmp_path)["verified"] is True


# ── the verify checks themselves ──────────────────────────────────────
def test_verify_catches_an_undeclared_import(tmp_path):
    """The failure it exists for: a project that runs on your machine because
    of something you installed months ago, and not on a clean one."""
    root = tmp_path / "p"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname="p"\ndependencies = []\n', encoding="utf-8")
    (root / "mod.py").write_text("import requests\n", encoding="utf-8")
    check = next(c for c in scaffold.verify(root, run_tests=False) if "import" in c.name)
    assert check.ok is False
    assert "requests" in check.detail


def test_verify_accepts_the_standard_library(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname="p"\ndependencies = []\n', encoding="utf-8")
    (root / "mod.py").write_text("import json\nfrom pathlib import Path\n", encoding="utf-8")
    assert next(c for c in scaffold.verify(root, run_tests=False) if "import" in c.name).ok is True


def test_verify_counts_a_dev_extra_as_declared(tmp_path):
    """pytest lives in `optional-dependencies`, which is where a test runner
    belongs. Reading only `dependencies` made every generated project look like
    it imported something it never declared."""
    root = tmp_path / "p"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname="p"\ndependencies = []\n\n'
        '[project.optional-dependencies]\ndev = ["pytest>=8"]\n', encoding="utf-8")
    (root / "test_x.py").write_text("import pytest\n", encoding="utf-8")
    assert next(c for c in scaffold.verify(root, run_tests=False) if "import" in c.name).ok is True


def test_verify_accepts_a_project_importing_itself(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname="p"\ndependencies = []\n', encoding="utf-8")
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "main.py").write_text("from pkg import thing\n", encoding="utf-8")
    assert next(c for c in scaffold.verify(root, run_tests=False) if "import" in c.name).ok is True


def test_verify_flags_an_empty_file(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "empty.py").write_text("", encoding="utf-8")
    assert next(c for c in scaffold.verify(root, run_tests=False) if "niepuste" in c.name).ok is False


def test_verify_catches_a_bad_dockerfile(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "Dockerfile").write_text("FROM python:latest\nCMD ['x']\n", encoding="utf-8")
    check = next(c for c in scaffold.verify(root, run_tests=False) if "Dockerfile" in c.name)
    assert check.ok is False
    assert "runs-as-root" in check.detail


def test_verify_leaves_no_pytest_cache_behind(tmp_path):
    """The caches the test run creates would be committed by the next person."""
    scaffold.build("shop", "api", tmp_path)
    assert not list((tmp_path / "shop").rglob(".pytest_cache"))
    assert not list((tmp_path / "shop").rglob("__pycache__"))


# ── the static template ───────────────────────────────────────────────
def test_the_static_template_works_without_a_build_step(tmp_path):
    built = scaffold.build("hello", "static", tmp_path)
    assert built["verified"] is True
    html = (tmp_path / "hello" / "index.html").read_text(encoding="utf-8")
    assert "<script src=" not in html
    assert '<link rel="stylesheet"' not in html


def test_the_static_page_needs_no_network_to_render(tmp_path):
    """A page that fetches a font or a stylesheet is a page that renders wrong
    offline, and slow everywhere."""
    scaffold.build("hello", "static", tmp_path)
    html = (tmp_path / "hello" / "index.html").read_text(encoding="utf-8")
    assert "http://" not in html and "https://" not in html
    assert "localStorage" in html


# ── the CLI ───────────────────────────────────────────────────────────
def test_the_cli_writes_and_reports(tmp_path, capsys, monkeypatch):
    from ultron.cli import main

    monkeypatch.chdir(tmp_path)
    assert main(["scaffold", "nowy_projekt", "--template", "static"]) == 0
    out = capsys.readouterr().out
    assert "nowy_projekt" in out
    assert "✓" in out
    assert (tmp_path / "nowy_projekt" / "index.html").is_file()


def test_the_cli_exits_nonzero_when_it_cannot_write(tmp_path, monkeypatch):
    from ultron.cli import main

    (tmp_path / "taken").mkdir()
    (tmp_path / "taken" / "x").write_text("x", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(["scaffold", "taken", "--template", "api"]) == 2
