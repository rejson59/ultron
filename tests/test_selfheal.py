"""Traceback analysis, guarded patching, rollback, and the healer loop."""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

import pytest

from ultron.selfheal.analyzer import analyze_traceback, extract_scope
from ultron.selfheal.healer import Healer
from ultron.selfheal.patcher import PatchEngine, PatchProposal

BROKEN = '''"""Module under test."""


def divide(a, b):
    return a / b


def total(items):
    return sum(items)
'''

FIXED_DIVIDE = """def divide(a, b):
    if b == 0:
        return None
    return a / b
"""


def _real_traceback(tmp_path: Path) -> str:
    import linecache

    linecache.clearcache()
    sys.modules.pop("victim", None)
    module_path = tmp_path / "victim.py"
    module_path.write_text(BROKEN, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        import importlib

        module = importlib.import_module("victim")
        try:
            module.divide(1, 0)
        except ZeroDivisionError:
            return traceback.format_exc()
        finally:
            importlib.reload(module)
    finally:
        sys.path.remove(str(tmp_path))


class TestAnalyzer:
    def test_finds_first_party_frame(self, tmp_path):
        tb = _real_traceback(tmp_path)
        report = analyze_traceback(tb, root=tmp_path)
        assert report.found
        assert report.exception_type == "ZeroDivisionError"
        assert report.target_file.name == "victim.py"
        assert report.function_name == "divide"

    def test_ignores_library_frames(self, tmp_path):
        tb = _real_traceback(tmp_path)
        report = analyze_traceback(tb, root=tmp_path)
        # the test-harness file also lives in this repo, so first-party frames
        # may include it — but the *selected target* must be the app module
        # inside the engine root, i.e. the innermost relevant frame.
        assert report.target_file == (tmp_path / "victim.py").resolve()
        assert report.function_name == "divide"

    def test_no_traceback(self):
        report = analyze_traceback("", root=Path("/nowhere"))
        assert not report.found

    def test_empty_input_does_not_crash(self):
        assert analyze_traceback("total nonsense").found is False

    def test_extract_scope_returns_function(self):
        scope, name, (start, end) = extract_scope(BROKEN, line_number=5)
        assert name == "divide"
        assert "def divide" in scope
        assert start == 4

    def test_extract_scope_falls_back_to_window(self):
        scope, name, window = extract_scope("x = 1\ny = 2\nz = x + y\n", line_number=2)
        assert name == ""
        assert "y = 2" in scope


class TestPatchEngine:
    def _proposal(self, target: Path, original: str, patched: str) -> PatchProposal:
        return PatchProposal(patch_id="test123", target=target, original=original, patched=patched, explanation="fix")

    def test_refuses_outside_root(self, tmp_path):
        engine = PatchEngine(root=tmp_path / "repo", history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
        ok, reason = engine.is_patchable(Path("/etc/passwd"))
        assert not ok
        assert "outside" in reason

    def test_refuses_protected_file(self, tmp_path):
        target = tmp_path / "src" / "ultron" / "selfheal" / "patcher.py"
        target.parent.mkdir(parents=True)
        target.write_text("x = 1\n")
        engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
        ok, reason = engine.is_patchable(target)
        assert not ok
        assert "protected" in reason

    def test_refuses_tests_dir(self, tmp_path):
        target = tmp_path / "tests" / "test_x.py"
        target.parent.mkdir(parents=True)
        target.write_text("x = 1\n")
        engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
        ok, reason = engine.is_patchable(target)
        assert not ok

    def test_refuses_deleting_symbols(self, tmp_path):
        target = tmp_path / "mod.py"
        original = "def a():\n    return 1\n\ndef b():\n    return 2\n"
        target.write_text(original)
        engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
        proposal = self._proposal(target, original, "def a():\n    return 1\n")
        ok, reason = engine.validate(proposal)
        assert not ok
        assert "delete" in reason

    def test_refuses_syntax_errors(self, tmp_path):
        target = tmp_path / "mod.py"
        original = "def a():\n    return 1\n"
        target.write_text(original)
        engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
        ok, reason = engine.validate(self._proposal(target, original, "def a(:\n"))
        assert not ok
        assert "parse" in reason

    def test_apply_and_rollback(self, tmp_path):
        target = tmp_path / "mod.py"
        target.write_text(BROKEN, encoding="utf-8")
        engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
        patched_source = BROKEN.replace("def divide(a, b):\n    return a / b\n", FIXED_DIVIDE)
        proposal = self._proposal(target, BROKEN, patched_source)
        ok, reason = engine.validate(proposal)
        assert ok, reason
        engine.apply(proposal)
        assert "if b == 0" in target.read_text()

        outcome = engine.rollback(proposal.patch_id)
        assert outcome.success
        assert target.read_text() == BROKEN
        assert engine.history()[0]["status"] == "rolled_back"

    def test_refuses_if_file_changed_since_proposal(self, tmp_path):
        target = tmp_path / "mod.py"
        target.write_text(BROKEN)
        engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
        proposal = self._proposal(target, BROKEN, BROKEN + "\n# extra\n")
        target.write_text(BROKEN + "\n# concurrent edit\n")
        with pytest.raises(RuntimeError, match="changed on disk"):
            engine.apply(proposal)


class FakeLLM:
    """Returns a whole-file fix built from the file it was shown."""

    def __init__(self, fix_fragment: str, confidence: float = 0.9):
        self.fix_fragment = fix_fragment
        self.confidence = confidence

    def chat_json(self, messages, **kwargs):
        prompt = messages[-1]["content"]
        marker = prompt.index("RAW FILE (line-numbered):\n```python\n") + len("RAW FILE (line-numbered):\n```python\n")
        block = prompt[marker : prompt.index("\n```", marker)]
        lines = [line.split("| ", 1)[1] if "| " in line else line for line in block.splitlines()]
        patched = "\n".join(lines).replace(
            "def divide(a, b):\n    return a / b\n", self.fix_fragment
        )
        return {"replacement": patched + "\n", "explanation": "guard b == 0", "confidence": self.confidence}


def test_healer_patches_and_verifies(tmp_path):
    target = tmp_path / "victim.py"
    target.write_text(BROKEN, encoding="utf-8")
    tb = _real_traceback(tmp_path)
    engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
    healer = Healer(FakeLLM(FIXED_DIVIDE), engine=engine)

    outcome = healer.heal(tb, verification=lambda: (True, "ok"))
    assert outcome.success, outcome.message
    assert "if b == 0" in target.read_text()
    assert outcome.patch_id


def test_healer_rolls_back_when_verification_fails(tmp_path):
    target = tmp_path / "victim.py"
    target.write_text(BROKEN, encoding="utf-8")
    tb = _real_traceback(tmp_path)
    engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
    healer = Healer(FakeLLM(FIXED_DIVIDE), engine=engine)

    outcome = healer.heal(tb, verification=lambda: (False, "tests broke"))
    assert not outcome.success
    assert outcome.rolled_back
    assert target.read_text() == BROKEN


def test_healer_refuses_low_confidence(tmp_path):
    target = tmp_path / "victim.py"
    target.write_text(BROKEN, encoding="utf-8")
    tb = _real_traceback(tmp_path)
    engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
    healer = Healer(FakeLLM(FIXED_DIVIDE, confidence=0.0), engine=engine)

    outcome = healer.heal(tb)
    assert not outcome.success
    assert target.read_text() == BROKEN


def test_dry_run_does_not_write(tmp_path):
    target = tmp_path / "victim.py"
    target.write_text(BROKEN, encoding="utf-8")
    tb = _real_traceback(tmp_path)
    engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
    healer = Healer(FakeLLM(FIXED_DIVIDE), engine=engine)

    outcome = healer.heal(tb, dry_run=True)
    assert outcome.success
    assert outcome.diff
    assert target.read_text() == BROKEN


def test_healer_without_target_reports_cleanly(tmp_path):
    engine = PatchEngine(root=tmp_path, history_path=tmp_path / "h.json", backups_dir=tmp_path / "b")
    healer = Healer(FakeLLM(FIXED_DIVIDE), engine=engine)
    outcome = healer.heal("hello there")
    assert not outcome.success
    assert "first-party" in outcome.message
