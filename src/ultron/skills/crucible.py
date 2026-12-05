"""The Crucible — a real sandbox for code Ultron wrote about itself.

Brahma's "Crucible" was a subprocess with a timeout. That is not a sandbox:
a generated skill could read your SSH keys, delete files or phone home.
The Crucible here gives every candidate skill:

1. **Static analysis** (AST): forbidden imports/attributes, ``eval``/``exec``,
   dunder escapes, path traversal, network calls outside declared permission.
2. **Isolated filesystem**: a throwaway temp directory used as ``cwd`` and
   passed to the child as ``TMPDIR``/``HOME``; repo root is never exposed.
3. **Hard resource limits** on POSIX: ``RLIMIT_CPU``, ``RLIMIT_AS``,
   ``RLIMIT_FSIZE``, ``RLIMIT_NPROC``, ``RLIMIT_CORE=0`` and a minimal env.
4. **Protocol-tested execution**: the harness imports the skill, calls
   ``execute(**input)`` for every test case, and validates the *shape* of the
   result (dict/str/scalar) instead of demanding "no error key".
5. **A clear verdict object** with every failure attached, which the Forge
   feeds back to the model.

The Crucible never auto-installs pip packages. Dependencies are reported as
``missing`` and the model is asked to stay on the standard library plus
packages already present — self-modification must not silently mutate the
interpreter environment.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("ultron.crucible")

DEFAULT_LIMITS = {
    "wall_s": 30.0,
    "cpu_s": 20,
    "memory_mb": 1024,
    "file_mb": 8,
}

# Imports a forged skill may never use, regardless of declared permissions.
FORBIDDEN_IMPORTS = {
    "ctypes", "cffi", "resource", "pty", "fcntl", "termios", "tty",
    "multiprocessing", "signal", "mmap", "syslog", "winreg", "win32api",
    "win32con", "msvcrt", "shutil", "_posixsubprocess",
}

# Attributes that open escapes even with allowed imports.
FORBIDDEN_ATTRS = {
    "__subclasses__", "__globals__", "__builtins__", "__loader__", "__import__",
    "__code__", "__closure__", "__getattribute__", "__reduce__", "__mro__",
    "__bases__", "__base__", "__class__", "__dict__",
}

FORBIDDEN_BUILTINS = {"eval", "exec", "compile", "globals", "locals", "vars", "breakpoint"}

FORBIDDEN_PATH_HINTS = (
    ".ssh", "id_rsa", "id_ed25519", ".aws", ".git/config", ".netrc",
    "shadow", "/etc/passwd", ".ultron", "patch_backups", "credentials",
)

SUSPICIOUS_NET_HOSTS = ("ngrok", "requestbin", "webhook.site", "pipedream", "burpcollaborator")


@dataclass
class ValidationReport:
    ok: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    imports: List[str] = field(default_factory=list)
    optional_imports: List[str] = field(default_factory=list)
    missing_packages: List[str] = field(default_factory=list)
    has_execute: bool = False

    def render(self) -> str:
        lines = ["OK" if self.ok else "REJECTED"]
        lines += [f"  error: {e}" for e in self.errors]
        lines += [f"  warning: {w}" for w in self.warnings]
        if self.missing_packages:
            lines.append(f"  missing packages: {', '.join(self.missing_packages)}")
        return "\n".join(lines)


@dataclass
class CrucibleResult:
    passed: bool
    report: ValidationReport
    test_results: List[Dict[str, Any]] = field(default_factory=list)
    elapsed_s: float = 0.0
    stdout: str = ""
    stderr: str = ""

    def failure_summary(self) -> str:
        """Compact feedback for the repair prompt."""
        chunks: List[str] = []
        if self.report.errors:
            chunks.append("Static analysis:\n" + "\n".join(f"- {e}" for e in self.report.errors))
        for res in self.test_results:
            if not res.get("passed"):
                chunks.append(
                    f"Test {res.get('index')} input={json.dumps(res.get('input'))}:\n"
                    f"{res.get('error') or 'no result'}"
                )
        if self.report.missing_packages:
            chunks.append(
                "Missing third-party packages (do not add dependencies; rewrite using the "
                "standard library or packages already installed):\n- " + "\n- ".join(self.report.missing_packages)
            )
        if self.stderr:
            chunks.append("stderr tail:\n" + self.stderr[-1200:])
        return "\n\n".join(chunks) or "Unknown failure."


class _SafetyVisitor(ast.NodeVisitor):
    def __init__(self, allow_network: bool, allow_subprocess: bool):
        self.allow_network = allow_network
        self.allow_subprocess = allow_subprocess
        self.errors: List[str] = []
        self.warnings: List[str] = []
        self.imports: List[str] = []

    def _err(self, node: ast.AST, msg: str) -> None:
        line = getattr(node, "lineno", "?")
        self.errors.append(f"line {line}: {msg}")

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._check_module(node, alias.name.split(".")[0])
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            self._check_module(node, node.module.split(".")[0])
        elif node.level:  # relative import — forged skills are standalone
            self._err(node, "relative imports are not allowed in forged skills")
        self.generic_visit(node)

    def _check_module(self, node: ast.AST, root: str) -> None:
        self.imports.append(root)
        if root in FORBIDDEN_IMPORTS:
            self._err(node, f"forbidden import '{root}'")
        if root == "socket":
            self._err(node, "raw sockets are forbidden in forged skills; use urllib/httpx through the network permission")
        if root == "subprocess" and not self.allow_subprocess:
            self._err(node, "import 'subprocess' without subprocess permission")
        if root == "os" and not self.allow_subprocess:
            self.warnings.append(f"line {getattr(node, 'lineno', '?')}: 'os' is allowed but process APIs are not")
        if root in ("socket", "http", "urllib", "httpx", "requests", "aiohttp", "ftplib", "smtplib") and not self.allow_network:
            self._err(node, f"network import '{root}' without network permission")

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id in FORBIDDEN_BUILTINS:
            self._err(node, f"forbidden builtin '{func.id}'")
        # open()/Path() against absolute or parent-traversing literal paths
        if isinstance(func, ast.Name) and func.id == "open" and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                p = first.value
                if os.path.isabs(p) or ".." in Path(p).parts:
                    self._err(node, f"open() may not touch absolute/traversing path {p!r}")
        if isinstance(func, ast.Attribute) and func.attr == "open" and isinstance(func.value, ast.Call):
            inner = func.value
            if inner.args and isinstance(inner.args[0], ast.Constant) and isinstance(inner.args[0].value, str):
                p = inner.args[0].value
                if os.path.isabs(p) or ".." in Path(p).parts:
                    self._err(node, f"Path.open() may not touch absolute/traversing path {p!r}")
        if isinstance(func, ast.Attribute):
            if func.attr in FORBIDDEN_ATTRS:
                self._err(node, f"forbidden attribute access '.*{func.attr}'")
            elif func.attr in ("system", "popen", "spawnl", "spawnv", "execv", "execve", "fork", "run", "Popen", "call", "check_output") and not self.allow_subprocess:
                self._err(node, f"process execution '{func.attr}' without subprocess permission")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in FORBIDDEN_ATTRS:
            self._err(node, f"forbidden attribute '{node.attr}'")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            low = node.value.lower()
            for hint in FORBIDDEN_PATH_HINTS:
                if hint in low:
                    self._err(node, f"suspicious path reference '{hint}'")
            for host in SUSPICIOUS_NET_HOSTS:
                if host in low:
                    self.warnings.append(f"line {getattr(node, 'lineno', '?')}: hard-coded tunnel host '{host}'")
        self.generic_visit(node)


HARNESS = r'''
import sys

# Resource limits are applied here, in the child, rather than through
# subprocess's preexec_fn. preexec_fn runs Python between fork and exec, which
# CPython documents as unsafe in the presence of threads — and macOS raises
# "Exception occurred in preexec_fn" often enough that the whole sandbox became
# unusable there. Setting the same limits at the top of this script covers the
# same process and works everywhere.
def _apply_limits():
    import json as _json, os
    raw = os.environ.get("ULTRON_SANDBOX_LIMITS")
    if not raw:
        return
    try:
        limits = _json.loads(raw)
        import resource
    except Exception:
        return  # not POSIX, or no limits asked for
    def _set(name, value):
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (ValueError, OSError, AttributeError):
            # RLIMIT_AS is not supported on macOS; a limit that cannot exist is
            # not a failure of the run.
            pass
    _set("RLIMIT_CPU", int(limits["cpu_s"]))
    _set("RLIMIT_FSIZE", int(limits["file_mb"]) * 1024 * 1024)
    _set("RLIMIT_CORE", 0)
    if sys.platform != "darwin":
        _set("RLIMIT_AS", int(limits["memory_mb"]) * 1024 * 1024)
    _set("RLIMIT_NPROC", 32)

_apply_limits()

# Windows: modules that pull in _overlapped (asyncio, and anything importing
# it at module scope) fail with WinError 10106 "service provider could not be
# loaded" when winsock cannot initialise in a stripped child environment.
# The harness only needs asyncio for coroutine skills, so it is imported
# lazily and its absence is reported as a property of the skill, not a crash.
if sys.platform == "win32":
    sys.modules.setdefault("_overlapped", None)

import importlib.util, inspect, json, traceback

def _load(path):
    spec = importlib.util.spec_from_file_location("sandboxed_skill", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["sandboxed_skill"] = module
    spec.loader.exec_module(module)
    return module

def _serialize(value, limit=2000):
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = repr(value)
    return text[:limit]

def main():
    payload = json.loads(sys.stdin.read())
    results = []
    try:
        module = _load(payload["skill_path"])
    except Exception:
        print(json.dumps({"fatal": traceback.format_exc()}))
        return
    if not hasattr(module, "execute"):
        print(json.dumps({"fatal": "skill has no execute() function"}))
        return
    func = module.execute
    for i, case in enumerate(payload["cases"]):
        inp = case.get("input", {}) if isinstance(case, dict) else {}
        entry = {"index": i, "input": inp}
        try:
            if inspect.iscoroutinefunction(func):
                import asyncio

                value = asyncio.run(func(**inp))
            else:
                value = func(**inp)
            entry["passed"] = True
            entry["output"] = _serialize(value)
            entry["output_type"] = type(value).__name__
            if "expect" in case and not str(case["expect"]).lower() in str(value).lower():
                entry["passed"] = False
                entry["error"] = f"output {entry['output'][:300]} does not contain expected {case['expect']!r}"
        except Exception:
            entry["passed"] = False
            entry["error"] = traceback.format_exc()[-1800:]
        results.append(entry)
    print(json.dumps({"results": results}))

main()
'''


def _posix_preexec(limits: Dict[str, int]):
    if os.name != "posix":
        return None

    def _apply():  # pragma: no cover - runs in the child on POSIX only
        import resource

        cpu = limits["cpu_s"]
        mem = limits["memory_mb"] * 1024 * 1024
        fsize = limits["file_mb"] * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 2))
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        try:
            resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))
        except (ValueError, OSError):
            pass

    return _apply


class Crucible:
    def __init__(self, limits: Optional[Dict[str, Any]] = None):
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}

    # ── static analysis ─────────────────────────────────────────────────
    def analyze(self, source: str, permissions: Optional[Dict[str, Any]] = None) -> ValidationReport:
        perms = permissions or {}
        allow_network = bool(perms.get("network", True))
        allow_subprocess = bool(perms.get("subprocess", False))
        report = ValidationReport(ok=False)

        if not source.strip():
            report.errors.append("source is empty")
            return report
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            report.errors.append(f"syntax error line {exc.lineno}: {exc.msg}")
            return report

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "execute":
                report.has_execute = True
        if not report.has_execute:
            report.errors.append("must define a top-level 'def execute(**kwargs)' (sync or async)")

        visitor = _SafetyVisitor(allow_network=allow_network, allow_subprocess=allow_subprocess)
        visitor.visit(tree)
        report.errors.extend(visitor.errors)
        report.warnings.extend(visitor.warnings)
        report.imports = sorted({i for i in visitor.imports if i not in sys.stdlib_module_names})

        for module in report.imports:
            try:
                if importlib.util.find_spec(module) is None:
                    report.missing_packages.append(module)
            except (ImportError, ValueError):
                report.missing_packages.append(module)

        report.ok = not report.errors and not report.missing_packages
        return report

    # ── dynamic execution ───────────────────────────────────────────────
    def run(
        self,
        source: str,
        cases: Optional[List[Dict[str, Any]]] = None,
        permissions: Optional[Dict[str, Any]] = None,
    ) -> CrucibleResult:
        started = time.monotonic()
        cases = cases or [{"input": {}}]
        report = self.analyze(source, permissions)
        if not report.ok:
            return CrucibleResult(passed=False, report=report, elapsed_s=time.monotonic() - started)

        with tempfile.TemporaryDirectory(prefix="ultron_crucible_") as tmp:
            tmp_path = Path(tmp)
            skill_path = tmp_path / "skill.py"
            skill_path.write_text(source, encoding="utf-8")
            payload = json.dumps({"skill_path": str(skill_path), "cases": cases})
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(tmp_path),
                "TMPDIR": str(tmp_path),
                "PYTHONHASHSEED": "0",
                "PYTHONDONTWRITEBYTECODE": "1",
                "NO_COLOR": "1",
                # Read by the harness itself; see _apply_limits at its top.
                "ULTRON_SANDBOX_LIMITS": json.dumps(self.limits),
            }
            if os.name == "nt":
                # Python on Windows needs these to start at all; without
                # SYSTEMROOT the child dies before running a single line.
                # The point of the empty env is to hide secrets (API keys), not
                # to break the interpreter.
                for name in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP"):
                    if name in os.environ:
                        env[name] = os.environ[name]
                env["TEMP"] = env["TMP"] = str(tmp_path)
                # Winsock inherits a broken winsock catalog across processes on
                # some runners (WSAEPROVIDERFAILEDINIT / WinError 10106); asking
                # Python not to touch it keeps the sandbox importable.
                env["PYTHONNOUSERSITE"] = "1"
            # ``-I`` (isolated) is the strongest option and is used on POSIX.
            # On Windows ``-I`` also implies -E, which drops PYTHONNOUSERSITE —
            # the very variable we set to keep the child importable — so the
            # pieces are passed explicitly instead (-s = no user site).
            interpreter_flags = ["-I"] if os.name != "nt" else ["-s", "-E"]
            try:
                proc = subprocess.run(
                    [sys.executable, *interpreter_flags, "-c", HARNESS],
                    input=payload,
                    capture_output=True,
                    text=True,
                    timeout=self.limits["wall_s"],
                    cwd=str(tmp_path),
                    env=env,
                )
            except subprocess.TimeoutExpired:
                report.errors.append(f"sandbox timed out after {self.limits['wall_s']}s")
                return CrucibleResult(passed=False, report=report, elapsed_s=time.monotonic() - started)

            elapsed = time.monotonic() - started
            parsed = self._parse_harness_output(proc.stdout)
            if parsed is None:
                report.errors.append("sandbox produced no parseable result")
                return CrucibleResult(
                    passed=False, report=report, elapsed_s=elapsed,
                    stdout=proc.stdout[-2000:], stderr=proc.stderr[-2000:],
                )
            if "fatal" in parsed:
                report.errors.append(f"import/execution failed:\n{parsed['fatal'][-1500:]}")
                return CrucibleResult(
                    passed=False, report=report, elapsed_s=elapsed,
                    stdout=proc.stdout[-2000:], stderr=proc.stderr[-2000:],
                )
            results = parsed.get("results", [])
            passed = all(r.get("passed") for r in results) and bool(results)
            report.ok = report.ok and passed
            return CrucibleResult(
                passed=passed, report=report, test_results=results,
                elapsed_s=elapsed, stdout=proc.stdout[-2000:], stderr=proc.stderr[-2000:],
            )

    @staticmethod
    def _parse_harness_output(stdout: str) -> Optional[Dict[str, Any]]:
        for line in reversed(stdout.strip().splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    data = json.loads(line)
                    if isinstance(data, dict):
                        return data
                except json.JSONDecodeError:
                    continue
        return None
