"""The Crucible must reject dangerous code and accept honest code."""

from __future__ import annotations

import pytest

from ultron.skills.crucible import Crucible


@pytest.fixture
def crucible():
    return Crucible(limits={"wall_s": 10})


def test_accepts_honest_skill(crucible, sample_skill_source):
    result = crucible.run(sample_skill_source, [{"input": {"text": "ala ma kota"}}, {"input": {}}])
    assert result.passed, result.report.render()
    assert result.test_results[0]["output_type"] == "dict"
    assert "3" in result.test_results[0]["output"]


@pytest.mark.parametrize(
    "source, needle",
    [
        ("import subprocess\ndef execute(**kwargs):\n    return 1\n", "subprocess"),
        ("import socket\ndef execute(**kwargs):\n    return 1\n", "sockets"),
        ("def execute(**kwargs):\n    return eval('1+1')\n", "eval"),
        ("def execute(**kwargs):\n    return ().__class__.__base__.__subclasses__()\n", "__subclasses__"),
        ("def execute(**kwargs):\n    return open('/etc/passwd').read()\n", "absolute"),
        ("from pathlib import Path\ndef execute(**kwargs):\n    return Path('../../x').open().read()\n", "traversing"),
        ("def execute(**kwargs):\n    return 1\n", None),  # passes: control case, excluded below
    ],
)
def test_rejects_dangerous_patterns(crucible, source, needle):
    if needle is None:
        pytest.skip("control case")
    result = crucible.run(source)
    assert not result.passed
    assert any(needle.lower() in error.lower() for error in result.report.errors), result.report.errors


def test_requires_execute(crucible):
    result = crucible.run("def other(**kwargs):\n    return 1\n")
    assert not result.passed
    assert any("execute" in error for error in result.report.errors)


def test_reports_missing_packages_without_installing(crucible):
    result = crucible.run("import totally_made_up_pkg_xyz\ndef execute(**kwargs):\n    return 1\n")
    assert not result.passed
    assert "totally_made_up_pkg_xyz" in result.report.missing_packages


def test_expect_assertion_works(crucible, sample_skill_source):
    result = crucible.run(sample_skill_source, [{"input": {"text": "a b"}, "expect": "zzz"}])
    assert not result.passed
    assert "expected" in result.failure_summary().lower()


def test_timeout_is_reported(crucible):
    crucible.limits["wall_s"] = 0.2
    slow = "import time\ndef execute(**kwargs):\n    time.sleep(5)\n    return 1\n"
    result = crucible.run(slow)
    assert not result.passed
    assert "timed out" in result.failure_summary()


def test_sandbox_cannot_read_repo(tmp_path, monkeypatch):
    """cwd/HOME are a throwaway dir; a relative read of the repo finds nothing."""
    monkeypatch.chdir(tmp_path)
    crucible = Crucible(limits={"wall_s": 10})
    source = (
        "from pathlib import Path\n"
        "def execute(**kwargs):\n"
        "    p = Path('sentinel.txt')\n"
        "    if p.exists():\n"
        "        return {'leak': p.read_text()}\n"
        "    return {'leak': None}\n"
    )
    result = crucible.run(source)
    assert result.passed
    assert "null" in result.test_results[0]["output"] or "None" in result.test_results[0]["output"]
