"""Hot-loading registry of skills.

A skill is discovered from a directory containing ``manifest.json`` and an
entrypoint file. Loading is lazy (on first call) so a broken skill cannot
poison the process at import time, and reloading replaces the module object
atomically under a lock — which is what makes *self-written skills usable
without restarting Ultron*.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..audit import record as audit_record
from .loader import load_module_from_source, purge_module_names
from .manifest import ManifestError, SkillManifest

logger = logging.getLogger("ultron.registry")


class SkillError(RuntimeError):
    """Raised when a skill cannot be loaded or executed."""


def _is_builtin_root(root: Path) -> bool:
    """Whether a search path is the package's own `skills/builtin` folder.

    Compared by resolved path rather than by name: a user is allowed to have a
    folder called `builtin`, and it would not be ours.
    """
    try:
        from ..paths import builtin_skills_dir

        return Path(root).resolve() == builtin_skills_dir().resolve()
    except Exception:
        return False


@dataclass
class LoadedSkill:
    manifest: SkillManifest
    directory: Path
    module: Any = None
    loaded_at: float = 0.0
    invocations: int = 0
    last_error: Optional[str] = None
    last_latency_ms: Optional[int] = None
    #: True when this skill shipped with the package rather than being forged.
    #: The registry could not answer that before, so every caller that wanted
    #: to say "you have 16 and you taught it 0" had to guess — and the window
    #: guessed wrong, showing 0 skills on a fresh install.
    builtin: bool = False

    @property
    def source_path(self) -> Path:
        return self.directory / self.manifest.entrypoint


class SkillRegistry:
    """Thread-safe directory-backed skill registry with hot reload."""

    def __init__(self, search_paths: Iterable[Path]):
        self.search_paths = [Path(p) for p in search_paths]
        self._skills: Dict[str, LoadedSkill] = {}
        self._lock = threading.RLock()

    # ── discovery ───────────────────────────────────────────────────────
    def discover(self) -> Dict[str, LoadedSkill]:
        """(Re)scan all search paths. Keeps modules of already-known skills."""
        with self._lock:
            found: Dict[str, LoadedSkill] = {}
            for root in self.search_paths:
                if not root.is_dir():
                    continue
                for child in sorted(root.iterdir()):
                    if not child.is_dir() or child.name.startswith((".", "_")):
                        continue
                    manifest_file = child / "manifest.json"
                    if not manifest_file.is_file():
                        continue
                    try:
                        manifest = SkillManifest.load(manifest_file)
                    except ManifestError as exc:
                        logger.warning("Skipping %s: %s", child, exc)
                        continue
                    # Which search path a skill came from is the only reliable
                    # signal: a forged skill is written into the user directory,
                    # a built-in lives inside the package.
                    is_builtin = _is_builtin_root(root)
                    existing = self._skills.get(manifest.name)
                    if existing and existing.directory == child and existing.manifest.version == manifest.version:
                        found[manifest.name] = existing
                    else:
                        found[manifest.name] = LoadedSkill(
                            manifest=manifest, directory=child, builtin=is_builtin
                        )
            self._skills = found
            logger.info("registry discovered %d skill(s) in %s", len(found), [str(p) for p in self.search_paths])
            return dict(found)

    def list(self) -> List[LoadedSkill]:
        with self._lock:
            return sorted(self._skills.values(), key=lambda s: s.manifest.name)

    def get(self, name: str) -> LoadedSkill:
        with self._lock:
            if name not in self._skills:
                raise SkillError(f"Unknown skill {name!r}. Known: {sorted(self._skills)}")
            return self._skills[name]

    # ── (un)loading ─────────────────────────────────────────────────────
    def _module_name(self, skill: LoadedSkill) -> str:
        return f"ultron_skill_{skill.manifest.name}"

    def load(self, name: str) -> LoadedSkill:
        with self._lock:
            skill = self.get(name)
            source = skill.source_path
            if not source.is_file():
                raise SkillError(f"Entrypoint missing for {name}: {source}")
            module_name = self._module_name(skill)
            try:
                module = load_module_from_source(source, module_name)
            except Exception as exc:
                skill.last_error = traceback.format_exc()[-2000:]
                raise SkillError(f"Skill {name!r} failed to import: {exc}") from exc
            if not hasattr(module, "execute"):
                raise SkillError(f"Skill {name!r} defines no execute() function")
            skill.module = module
            skill.loaded_at = time.time()
            skill.last_error = None
            return skill

    def register(self, directory: Path) -> LoadedSkill:
        """Register a freshly forged skill directory immediately."""
        directory = Path(directory)
        manifest = SkillManifest.load(directory / "manifest.json")
        with self._lock:
            skill = LoadedSkill(manifest=manifest, directory=directory)
            self._skills[manifest.name] = skill
        self.load(manifest.name)
        audit_record("skill.registered", name=manifest.name, version=manifest.version, path=str(directory))
        return self.get(manifest.name)

    def unload(self, name: str) -> None:
        with self._lock:
            skill = self.get(name)
            purge_module_names(self._module_name(skill))
            skill.module = None

    def remove(self, name: str) -> bool:
        with self._lock:
            skill = self._skills.pop(name, None)
            if not skill:
                return False
            purge_module_names(self._module_name(skill))
        audit_record("skill.removed", name=name, path=str(skill.directory))
        return True

    # ── execution ───────────────────────────────────────────────────────
    def execute(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Run a skill synchronously. Returns a structured envelope."""
        arguments = arguments or {}
        try:
            skill = self.get(name)
            if skill.module is None:
                self.load(name)
            func = skill.module.execute
            started = time.monotonic()
            if inspect.iscoroutinefunction(func):
                value = asyncio.run(func(**arguments))
            else:
                value = func(**arguments)
            latency = int((time.monotonic() - started) * 1000)
            skill.invocations += 1
            skill.last_latency_ms = latency
            envelope = {"ok": True, "skill": name, "result": value, "latency_ms": latency}
            # A skill that changed something said how to reverse it; mention
            # that, so the user knows the offer exists.
            from .. import undo as undo_module

            if isinstance(value, dict) and value.get("undoable") and undo_module.can_undo():
                envelope["undoable"] = undo_module.peek()
            return envelope
        except Exception as exc:
            tb = traceback.format_exc()
            try:
                self.get(name).last_error = tb[-2000:]
            except SkillError:
                pass
            return {"ok": False, "skill": name, "error": f"{type(exc).__name__}: {exc}", "traceback": tb}

    async def execute_async(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        arguments = arguments or {}
        try:
            skill = self.get(name)
            if skill.module is None:
                self.load(name)
            func = skill.module.execute
            started = time.monotonic()
            if inspect.iscoroutinefunction(func):
                value = await func(**arguments)
            else:
                value = await asyncio.to_thread(func, **arguments)
            latency = int((time.monotonic() - started) * 1000)
            skill.invocations += 1
            skill.last_latency_ms = latency
            return {"ok": True, "skill": name, "result": value, "latency_ms": latency}
        except Exception as exc:
            tb = traceback.format_exc()
            try:
                self.get(name).last_error = tb[-2000:]
            except SkillError:
                pass
            return {"ok": False, "skill": name, "error": f"{type(exc).__name__}: {exc}", "traceback": tb}

    # ── routing ─────────────────────────────────────────────────────────
    def best_match(self, text: str, threshold: float = 0.5) -> Optional[Tuple[LoadedSkill, float]]:
        with self._lock:
            candidates: List[Tuple[LoadedSkill, float]] = []
            for skill in self._skills.values():
                if not skill.manifest.active:
                    continue
                score = skill.manifest.trigger_match(text)
                if score >= threshold:
                    candidates.append((skill, score))
            if not candidates:
                return None
            candidates.sort(key=lambda pair: pair[1], reverse=True)
            return candidates[0]

    def tool_declarations(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [s.manifest.tool_declaration() for s in self._skills.values() if s.manifest.active]
