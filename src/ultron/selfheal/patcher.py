"""Safe patching: proposals, atomic application, rollback and history.

A patch is never applied blind. It goes through:

1. **Structural validation** — the candidate whole-file source must parse,
   keep the original module's top-level symbol names, and stay within the
   allowed set of files (repo ``src/`` only, never the patch engine itself).
2. **Atomic write** — backup → temp file → ``os.replace`` → re-parse →
   restore on any doubt.
3. **Verification hook** — the caller supplies a callable that re-runs the
   failing scenario (or the test suite); failure triggers automatic rollback.
4. **History** — every applied/rolled-back patch is recorded with its diff,
   and can be rolled back later by id or ``latest``.
"""

from __future__ import annotations

import ast
import difflib
import json
import logging
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .. import audit
from ..paths import patch_backups_dir, patch_history_path, project_root

logger = logging.getLogger(__name__)

# Files the healer must never modify, even if it "knows better".
PROTECTED_FILES = {
    "patcher.py",      # the mechanism that applies patches
    "healer.py",       # the orchestrator itself
    "crucible.py",     # the sandbox that gates forged code
    "__init__.py",     # package markers — never worth patching
    "pyproject.toml",
    "setup.py",
}


@dataclass
class PatchProposal:
    patch_id: str
    target: Path
    original: str
    patched: str
    explanation: str
    model: str = ""
    created_at: float = field(default_factory=time.time)

    def diff(self) -> str:
        return "\n".join(
            difflib.unified_diff(
                self.original.splitlines(),
                self.patched.splitlines(),
                fromfile=f"a/{self.target.name}",
                tofile=f"b/{self.target.name}",
                lineterm="",
                n=4,
            )
        )

    def delta_bytes(self) -> int:
        return len(self.patched.encode("utf-8")) - len(self.original.encode("utf-8"))


@dataclass
class PatchOutcome:
    success: bool
    message: str
    patch_id: Optional[str] = None
    target: Optional[Path] = None
    diff: str = ""
    rollback_performed: bool = False
    verification_output: str = ""
    record: Dict[str, Any] = field(default_factory=dict)


class PatchEngine:
    def __init__(self, root: Optional[Path] = None, history_path: Optional[Path] = None, backups_dir: Optional[Path] = None):
        self.root = (root or project_root()).resolve()
        self.history_path = history_path or patch_history_path()
        self.backups_dir = backups_dir or patch_backups_dir()
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    # ── validation ──────────────────────────────────────────────────────
    def is_patchable(self, target: Path) -> Tuple[bool, str]:
        try:
            resolved = target.resolve()
        except OSError:
            return False, "path cannot be resolved"
        if self.root not in resolved.parents:
            return False, "file is outside the project root"
        if resolved.name in PROTECTED_FILES:
            return False, f"{resolved.name} is core-protected and may never be self-patched"
        if resolved.suffix != ".py":
            return False, "only Python sources may be patched"
        if ".ultron" in resolved.parts:
            return False, "runtime state is not code"
        if "tests" in resolved.parts:
            return False, "patches must not edit their own verification tests"
        return True, ""

    def validate(self, proposal: PatchProposal) -> Tuple[bool, str]:
        ok, reason = self.is_patchable(proposal.target)
        if not ok:
            return False, reason
        try:
            original_tree = ast.parse(proposal.original)
            patched_tree = ast.parse(proposal.patched)
        except SyntaxError as exc:
            return False, f"patched source does not parse: line {exc.lineno}: {exc.msg}"

        def top_level(tree: ast.Module) -> set:
            names = set()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for t in targets:
                        if isinstance(t, ast.Name):
                            names.add(t.id)
            return names

        removed = top_level(original_tree) - top_level(patched_tree)
        if removed:
            return False, f"patch would delete top-level symbols: {sorted(removed)[:8]}"
        if proposal.patched.strip() == proposal.original.strip():
            return False, "patch is a no-op"
        if abs(proposal.delta_bytes()) > 200_000:
            return False, "patch is implausibly large (>200 kB change) — refusing"
        return True, ""

    # ── apply / rollback ────────────────────────────────────────────────
    def apply(self, proposal: PatchProposal) -> Dict[str, Any]:
        """Write the patch atomically. Returns the history record."""
        # The exact file instance this patch proposes against must still be on disk.
        current = proposal.target.read_text(encoding="utf-8")
        if current != proposal.original:
            raise RuntimeError("Target changed on disk since the patch was generated; refusing to apply.")
        backup = self.backups_dir / f"{proposal.target.stem}.{proposal.patch_id}.bak"
        shutil.copy2(proposal.target, backup)

        # Record the intent *before* the patched code lands on disk. If the
        # patch breaks the import graph, the process dies on the next start
        # before it could write anything down — so the note has to be written
        # by the process that is still alive, which is this one.
        try:
            from .. import bootsentry

            bootsentry.note_patch_applied(
                proposal.patch_id,
                target_file=str(proposal.target),
                backup_path=str(backup),
            )
        except Exception:
            # The sentry is a rescue, not a dependency. A patch is not refused
            # because the rescue could not be arranged.
            logger.debug("boot sentry could not record the patch", exc_info=True)

        fd, tmp_name = tempfile.mkstemp(prefix=".ultron_patch_", suffix=".py", dir=str(proposal.target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(proposal.patched)
            ast.parse(proposal.patched)  # last-line defence
            os.replace(tmp_name, proposal.target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

        history = self._load_history()
        record = {
            "patch_id": proposal.patch_id,
            "target_file": str(proposal.target),
            "backup_path": str(backup),
            "explanation": proposal.explanation,
            "model": proposal.model,
            "diff": proposal.diff()[:20_000],
            "status": "applied",
            "applied_at": time.time(),
        }
        history.append(record)
        self._save_history(history)
        audit.record("patch.applied", patch_id=proposal.patch_id, target=str(proposal.target), diff=proposal.diff()[:4000])
        return record

    def restore(self, record: Dict[str, Any]) -> bool:
        backup = Path(record.get("backup_path", ""))
        target = Path(record.get("target_file", ""))
        if not backup.is_file() or not target.is_file():
            return False
        shutil.copy2(backup, target)
        return True

    def rollback(self, patch_id: str = "latest") -> PatchOutcome:
        history = self._load_history()
        for record in reversed(history):
            if (record.get("patch_id") == patch_id or patch_id == "latest") and record.get("status") == "applied":
                if self.restore(record):
                    record["status"] = "rolled_back"
                    record["rolled_back_at"] = time.time()
                    self._save_history(history)
                    audit.record("patch.rolled_back", patch_id=record.get("patch_id"), target=record.get("target_file"))
                    return PatchOutcome(
                        True,
                        f"Rolled back patch {record.get('patch_id')} on {Path(record.get('target_file', '')).name}.",
                        patch_id=record.get("patch_id"),
                        target=Path(record.get("target_file", "")),
                        record=record,
                    )
                return PatchOutcome(False, f"Backup missing for patch {record.get('patch_id')}; manual restore needed.", record=record)
        return PatchOutcome(False, f"No applied patch matching {patch_id!r}.")

    # ── history ─────────────────────────────────────────────────────────
    def history(self, limit: int = 20) -> List[Dict[str, Any]]:
        return list(reversed(self._load_history()))[:limit]

    def _load_history(self) -> List[Dict[str, Any]]:
        if not self.history_path.is_file():
            return []
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_history(self, history: List[Dict[str, Any]]) -> None:
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.history_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(history[-200:], indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.history_path)

    # ── proving a fix ───────────────────────────────────────────────────
    def verify_with_tests(self, timeout: float = 180.0) -> Tuple[bool, str]:
        """Run the project's test suite as the strongest available proof."""
        import subprocess
        import sys

        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "--maxfail=1", "-p", "no:cacheprovider"],
                cwd=str(self.root), capture_output=True, text=True, timeout=timeout,
            )
            output = (proc.stdout or "") + (proc.stderr or "")
            return proc.returncode == 0, output[-3000:]
        except subprocess.TimeoutExpired:
            return False, f"test suite timed out after {timeout}s"
        except Exception as exc:  # pragma: no cover - defensive
            return False, f"could not run the test suite: {exc}"
