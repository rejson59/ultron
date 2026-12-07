"""A Dockerfile is a policy written in YAML's ugly cousin.

Every finding here has a mechanism: root inside the container owns every file it
writes; `latest` means the build is not reproducible; `COPY . .` before the
install means a one-line change reinstalls the world. The tests that matter most
are the *negative* ones — a clean file must come back clean, or the checker
becomes noise nobody reads.
"""

from __future__ import annotations

import pytest

from ultron import dockercheck


BAD = """FROM python:latest
ENV API_KEY=sk-live-12345
COPY . /app
WORKDIR /app
RUN apt-get update && apt-get install -y curl
RUN pip install requests
RUN curl -sSL https://example.com/install.sh | sh
ADD https://example.com/tool.tar.gz /opt/
EXPOSE 22
CMD ["python", "-m", "app"]
"""

CLEAN = """FROM python:3.12-slim@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
RUN apt-get update && apt-get install -y --no-install-recommends curl \\
    && rm -rf /var/lib/apt/lists/*
COPY requirements.lock /app/
RUN pip install --no-cache-dir -r /app/requirements.lock
COPY . /app
RUN useradd -r app && chown -R app /app
USER app
CMD ["python", "-m", "app"]
"""


def codes(findings) -> set:
    return {f.code for f in findings}


# ── the findings ──────────────────────────────────────────────────────
def test_no_user_is_the_first_error():
    findings = dockercheck.inspect_dockerfile(BAD)
    assert findings[0].severity == "error"
    assert findings[0].code == "runs-as-root"


def test_a_secret_in_env_is_an_error_not_a_warning():
    """It is in the image history forever — a warning reads as 'later'."""
    found = [f for f in dockercheck.inspect_dockerfile(BAD) if f.code == "secret-in-build-arg"]
    assert found and found[0].severity == "error"


def test_curl_pipe_shell_is_an_error():
    assert "curl-pipe-shell" in codes(dockercheck.inspect_dockerfile(BAD))


def test_add_from_a_url_is_an_error():
    assert "add-remote-url" in codes(dockercheck.inspect_dockerfile(BAD))


def test_latest_base_image_is_flagged():
    assert "floating-base-image" in codes(dockercheck.inspect_dockerfile(BAD))


def test_apt_without_recommends_and_without_cleanup_is_flagged_twice():
    found = codes(dockercheck.inspect_dockerfile(BAD))
    assert "apt-recommends" in found
    assert "apt-cache-in-layer" in found


def test_pip_without_a_pin_is_flagged():
    assert "unpinned-pip" in codes(dockercheck.inspect_dockerfile(BAD))


def test_copy_before_install_is_flagged():
    assert "copy-before-install" in codes(dockercheck.inspect_dockerfile(BAD))


def test_an_admin_port_is_flagged():
    assert "expose-sensitive-port" in codes(dockercheck.inspect_dockerfile(BAD))


# ── the false alarms this version does not raise ──────────────────────
def test_a_clean_dockerfile_comes_back_clean():
    """The whole value is that a good file passes. A checker that always finds
    something is a checker people scroll past."""
    findings = dockercheck.inspect_dockerfile(CLEAN)
    assert findings == [], [f.code for f in findings]


def test_apt_cleanup_on_a_continued_line_counts_as_the_same_layer():
    """`RUN a && b \\` + `&& rm -rf …` is ONE layer. Checking line by line made
    every properly written apt install look broken."""
    text = (
        "FROM debian:12@sha256:" + "a" * 64 + "\n"
        "RUN apt-get update && apt-get install -y --no-install-recommends git \\\n"
        "    && rm -rf /var/lib/apt/lists/*\n"
        "USER app\n"
    )
    assert "apt-cache-in-layer" not in codes(dockercheck.inspect_dockerfile(text))


def test_a_pinned_base_image_is_not_flagged():
    assert "floating-base-image" not in codes(dockercheck.inspect_dockerfile(CLEAN))


def test_scratch_needs_no_user():
    """There is no process to drop privileges for in an empty image."""
    text = 'FROM scratch\nCOPY app /app\nENTRYPOINT ["/app"]\n'
    assert "runs-as-root" not in codes(dockercheck.inspect_dockerfile(text))


def test_a_local_add_is_info_not_an_error():
    text = "FROM debian:12\nCOPY x /x\nADD package.deb /tmp/\nUSER app\n"
    found = {f.code: f.severity for f in dockercheck.inspect_dockerfile(text)}
    assert found.get("add-instead-of-copy") == "info"


# ── compose ───────────────────────────────────────────────────────────
def test_privileged_is_an_error():
    text = "services:\n  a:\n    image: x:1\n    privileged: true\n"
    assert "privileged-container" in codes(dockercheck.inspect_compose(text))


def test_the_docker_socket_is_an_error():
    """Mounting the socket gives the container control of the host."""
    text = ("services:\n  a:\n    image: x:1\n    volumes:\n"
            "      - /var/run/docker.sock:/var/run/docker.sock\n")
    assert "docker-socket-mount" in codes(dockercheck.inspect_compose(text))


def test_a_database_published_on_all_interfaces_is_flagged():
    text = "services:\n  db:\n    image: postgres:16\n    ports:\n      - 5432:5432\n"
    assert "database-port-public" in codes(dockercheck.inspect_compose(text))


def test_a_database_bound_to_localhost_is_not_flagged():
    text = ("services:\n  db:\n    image: postgres:16\n    restart: always\n"
            "    ports:\n      - 127.0.0.1:5432:5432\n")
    assert "database-port-public" not in codes(dockercheck.inspect_compose(text))


def test_a_port_entry_is_read_as_a_scalar_not_a_mapping():
    """The first reader turned `5432:5432` into `{5432: 5432}` and the port check
    never ran — a silent miss on the finding that exposes a database."""
    parsed = dockercheck._simple_yaml("services:\n  a:\n    ports:\n      - 5432:5432\n")
    assert parsed["services"]["a"]["ports"] == ["5432:5432"]


def test_volumes_are_read_as_a_list():
    parsed = dockercheck._simple_yaml("services:\n  a:\n    volumes:\n      - /a:/b\n")
    assert parsed["services"]["a"]["volumes"] == ["/a:/b"]


def test_latest_in_compose_is_flagged():
    assert "floating-image" in codes(dockercheck.inspect_compose("services:\n  a:\n    image: redis:latest\n    restart: always\n"))


def test_a_compose_with_no_services_says_so():
    assert "no-services" in codes(dockercheck.inspect_compose("version: '3'\n"))


# ── the whole directory ───────────────────────────────────────────────
def test_audit_finds_both_files_in_a_directory(tmp_path):
    (tmp_path / "Dockerfile").write_text(BAD, encoding="utf-8")
    (tmp_path / "compose.yaml").write_text("services:\n  a:\n    image: x:1\n    privileged: true\n", encoding="utf-8")
    report = dockercheck.audit(tmp_path)
    assert len(report["files"]) == 2
    found = {f["code"] for f in report["findings"]}
    assert "runs-as-root" in found and "privileged-container" in found


def test_audit_on_an_empty_directory_does_not_claim_success(tmp_path):
    report = dockercheck.audit(tmp_path)
    assert report["findings"] == []
    assert "nie znaczy, że jest dobrze" in " ".join(report["advice"])


def test_audit_reads_a_single_file(tmp_path):
    path = tmp_path / "Dockerfile.prod"
    path.write_text(BAD, encoding="utf-8")
    assert dockercheck.audit(path)["findings"]


def test_a_missing_path_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        dockercheck.audit(tmp_path / "nope")


# ── advice ────────────────────────────────────────────────────────────
def test_the_advice_puts_user_before_everything_else():
    report = dockercheck.audit(_dir_with(BAD))
    assert "USER" in report["advice"][0]


def test_the_advice_says_a_secret_is_in_history_not_just_in_the_file():
    report = dockercheck.audit(_dir_with(BAD))
    joined = " ".join(report["advice"])
    assert "historii obrazu" in joined or "warstw" in joined


def _dir_with(text):
    import tempfile
    from pathlib import Path

    directory = Path(tempfile.mkdtemp())
    (directory / "Dockerfile").write_text(text, encoding="utf-8")
    return directory


# ── the CLI ───────────────────────────────────────────────────────────
def test_the_cli_exits_nonzero_on_errors(tmp_path, capsys):
    from ultron.cli import main

    (tmp_path / "Dockerfile").write_text(BAD, encoding="utf-8")
    assert main(["docker", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "runs-as-root" in out
    assert "secret-in-build-arg" in out


def test_the_cli_exits_zero_on_a_clean_dockerfile(tmp_path, capsys):
    from ultron.cli import main

    (tmp_path / "Dockerfile").write_text(CLEAN, encoding="utf-8")
    assert main(["docker", str(tmp_path)]) == 0
    assert "nic nie znalazły" in capsys.readouterr().out


# ── this repository's own Dockerfile ──────────────────────────────────
def test_the_project_dockerfile_passes_its_own_check():
    """The checker's second real client, after memory.db. A container image is
    part of `docker-devops` as much as the review is, and the review is a test
    so a line that undoes the hardening fails CI instead of being noticed."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    report = dockercheck.audit(root)
    docker_files = [f for f in report["files"] if Path(f).name in ("Dockerfile", "compose.yaml", "docker-compose.yml")]
    assert docker_files, "there is no Dockerfile to check"
    problems = [f for f in report["findings"] if f["severity"] in ("error", "warning")]
    assert problems == [], problems


def test_the_project_dockerfile_pins_its_dependencies():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    text = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "requirements.lock" in text
    lock = (root / "requirements.lock").read_text(encoding="utf-8")
    assert "httpx==" in lock and "pyyaml==" in lock


def test_pip_install_of_the_local_project_is_not_an_unpinned_dependency():
    """`pip install .` installs what is in the build context — its version is
    not a supply-chain pin, and flagging it made a correct file look wrong."""
    text = (
        "FROM python:3.12@sha256:" + "a" * 64 + "\n"
        "COPY . /app\nRUN pip install --no-cache-dir .\nUSER app\n"
    )
    assert "unpinned-pip" not in codes(dockercheck.inspect_dockerfile(text))
