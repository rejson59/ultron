"""Traceback analysis and AST-aware scope extraction.

Given a traceback string, find the *innermost first-party frame inside the
repository root*, extract the enclosing definition (function or method) plus
imports, and describe the exception. Everything else in the traceback —
site-packages, the stdlib, the interpreter — is ignored as a patch target.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..paths import project_root

_FRAME_RE = re.compile(
    r'File\s+["\'](?P<path>[^"\']+\.py)["\'],\s+line\s+(?P<line>\d+)(?:,\s+in\s+(?P<func>[^\n\r]+))?',
    re.IGNORECASE,
)

_STDLIB_HINTS = ("/lib/python", "/lib64/python", "site-packages", "dist-packages", "/.venv/", "/venv/")


@dataclass
class Frame:
    path: Path
    line: int
    function: Optional[str]
    first_party: bool


@dataclass
class TracebackReport:
    found: bool
    exception_type: str = ""
    exception_message: str = ""
    target_file: Optional[Path] = None
    line_number: Optional[int] = None
    function_name: Optional[str] = None
    frames: List[Frame] = field(default_factory=list)
    raw: str = ""

    def summary(self) -> str:
        if not self.target_file:
            return f"{self.exception_type}: {self.exception_message} (no first-party frame)"
        return (
            f"{self.exception_type}: {self.exception_message} "
            f"at {self.target_file.name}:{self.line_number} in {self.function_name or '<module>'}"
        )


def _is_first_party(path: Path, root: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    return root == resolved or root in resolved.parents


def analyze_traceback(tb_text: str, root: Optional[Path] = None) -> TracebackReport:
    root = (root or project_root()).resolve()
    report = TracebackReport(found=False, raw=tb_text or "")
    if not tb_text or not tb_text.strip():
        return report

    lines = [ln.strip() for ln in tb_text.strip().splitlines() if ln.strip()]
    if lines:
        last = lines[-1]
        exc_type, _, exc_msg = last.partition(":")
        report.exception_type = exc_type.strip()[:120]
        report.exception_message = exc_msg.strip()[:600]

    frames: List[Frame] = []
    for match in _FRAME_RE.finditer(tb_text):
        raw_path, line, func = match.group("path"), match.group("line"), match.group("func")
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = (root / candidate).resolve() if (root / candidate).exists() else candidate
        first_party = _is_first_party(candidate, root) and not any(h in str(candidate).lower() for h in _STDLIB_HINTS)
        frames.append(Frame(path=candidate, line=int(line), function=(func or "").strip() or None, first_party=first_party))
    report.frames = frames

    for frame in reversed(frames):  # innermost first
        if frame.first_party and frame.path.is_file():
            report.found = True
            report.target_file = frame.path.resolve()
            report.line_number = frame.line
            report.function_name = frame.function
            break
    return report


def extract_scope(source: str, line_number: int) -> Tuple[str, str, Tuple[int, int]]:
    """Return (scope_source, enclosing_name, (start_line, end_line)) — 1-based, inclusive.

    If the line sits inside a function/method/class, the *smallest* enclosing
    definition is returned. Otherwise imports plus a ±40 line window.
    """
    source_lines = source.splitlines(keepends=True)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _window(source_lines, line_number), "", (max(1, line_number - 40), line_number + 40)

    best: Optional[ast.AST] = None
    best_span = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start, end = node.lineno, getattr(node, "end_lineno", node.lineno)
            if start <= line_number <= end:
                span = end - start
                if best_span is None or span < best_span:
                    best, best_span = node, span
    if best is not None:
        start, end = best.lineno, getattr(best, "end_lineno", best.lineno)
        return "".join(source_lines[start - 1 : end]), getattr(best, "name", ""), (start, end)

    imports = [
        "".join(source_lines[n.lineno - 1 : getattr(n, "end_lineno", n.lineno)])
        for n in tree.body
        if isinstance(n, (ast.Import, ast.ImportFrom))
    ]
    window, _ = _window(source_lines, line_number)
    return ("".join(imports[:30]) + "\n" + window), "", (max(1, line_number - 40), min(len(source_lines), line_number + 40))


def _window(source_lines: List[str], line_number: int, radius: int = 40) -> Tuple[str, Tuple[int, int]]:
    start = max(0, line_number - radius - 1)
    end = min(len(source_lines), line_number + radius)
    return "".join(source_lines[start:end]), (start + 1, end)


def module_symbols(source: str) -> Dict[str, Any]:
    """A light index of what a module defines — used to sanity-check patches."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    return {
        "functions": [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))],
        "classes": [n.name for n in tree.body if isinstance(n, ast.ClassDef)],
        "imports": [ast.unparse(n) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))],
    }
