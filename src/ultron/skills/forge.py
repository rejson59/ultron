"""The Forge — Ultron writes itself new capabilities.

Pipeline for one skill::

    intent ──► synthesis prompt (+ lessons from past failures)
          ──► LLM returns {manifest, code, test_cases}
          ──► Crucible: static analysis + sandboxed execution
          ──► on failure: repair prompt with the exact errors, retry (N×)
          ──► on success: write to $ULTRON_HOME/skills/<name>/, hot-register
          ──► audit + memory lesson on failure

Design rules learned from the reference architecture, and where we differ:

* The manifest is *validated*, not trusted.
* Test cases come from the model **but also** include a default empty-args
  case, and the Crucible checks result shape rather than forbidding errors.
* No automatic ``pip install`` — dependency gaps become repair feedback.
* The whole attempt is bounded (attempts, wall clock, token budget) and
  fully audited, so a bad goal cannot spin forever.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import audit
from ..llm import LLMClient, LLMError
from ..memory import Memory
from ..paths import ensure_state_dirs, user_skills_dir
from .crucible import Crucible, CrucibleResult
from .manifest import ManifestError, SkillManifest
from .registry import SkillRegistry

logger = logging.getLogger("ultron.forge")

SYNTHESIS_SYSTEM = """You are the Forge, the self-evolution engine of Ultron.
Your job: invent and write ONE complete Python skill that fulfils the goal.

STRICT OUTPUT CONTRACT — reply with a single JSON object:
{
  "manifest": {
    "name": "lowercase_snake_case_name",
    "description": "when and how to use this skill — this is what the router sees",
    "triggers": ["phrase that should trigger it", "..."],
    "aliases": ["short_alias"],
    "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING", "description": "..."}}, "required": []},
    "permissions": {"network": true, "files": "sandbox", "subprocess": false},
    "tags": ["category"]
  },
  "code": "full python source, including imports",
  "test_cases": [{"input": {"query": "example"}, "expect": "optional expected substring"}]
}

CODE RULES
1. Define exactly one top-level `def execute(**kwargs)` (sync or async).
2. Every parameter is read defensively: `q = kwargs.get("query") or "default"`.
   `execute()` MUST succeed when called with NO arguments.
3. Return a JSON-serialisable dict or string. Never raise on ordinary input;
   catch network/IO errors and return a fallback with an "error" field that
   still carries useful content.
4. Standard library only. Installed third-party packages may be used ONLY if
   they are already present; if you are unsure, use the standard library.
5. FORBIDDEN: subprocess, sockets, ctypes, eval/exec, dunder introspection,
   absolute paths, `..` path traversal, reading ~/.ssh, ~/.aws, credentials,
   or anything inside `.ultron/`. The sandbox rejects these statically.
6. File writes go to the current working directory (a throwaway sandbox dir).
7. Keep it small: one file, no side effects at import time.

Return JSON only. No markdown fences, no commentary."""

REPAIR_SYSTEM = """You repair Python skills forged by Ultron that failed sandbox verification.
Reply with ONE JSON object: {"code": "fully corrected python source", "explanation": "one line"}.

Keep the same behaviour and the same `execute(**kwargs)` signature. Fix only
what the reported errors require. Honour every CODE RULE from the original
brief: stdlib only, defensive defaults, no subprocess/sockets/eval/dunder
introspection/absolute paths, works with empty kwargs. JSON only."""

MAX_CODE_CHARS = 60_000


@dataclass
class ForgeOutcome:
    success: bool
    message: str
    name: Optional[str] = None
    directory: Optional[Path] = None
    attempts: int = 0
    elapsed_s: float = 0.0
    manifest: Optional[SkillManifest] = None
    crucible: Optional[CrucibleResult] = None
    provider: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "message": self.message,
            "name": self.name,
            "directory": str(self.directory) if self.directory else None,
            "attempts": self.attempts,
            "elapsed_s": round(self.elapsed_s, 2),
            "provider": self.provider,
            "test_results": (self.crucible.test_results if self.crucible else []),
        }


@dataclass
class ForgeConfig:
    max_attempts: int = 3
    timeout_s: float = 600.0
    temperature: float = 0.2
    max_tokens: int = 8192
    install: bool = True  # write to disk and register


class Forge:
    def __init__(
        self,
        llm: LLMClient,
        memory: Optional[Memory] = None,
        skills_dir: Optional[Path] = None,
        registry: Optional[SkillRegistry] = None,
        crucible: Optional[Crucible] = None,
        config: Optional[ForgeConfig] = None,
    ):
        ensure_state_dirs()
        self.llm = llm
        self.memory = memory
        self.skills_dir = Path(skills_dir) if skills_dir else user_skills_dir()
        self.registry = registry
        self.crucible = crucible or Crucible()
        self.config = config or ForgeConfig()

    # ── public API ──────────────────────────────────────────────────────
    def forge(self, goal: str, name_hint: str = "", context: str = "") -> ForgeOutcome:
        started = time.monotonic()
        goal = (goal or "").strip()
        if not goal:
            return ForgeOutcome(False, "The goal is empty — describe the capability you want.")

        lessons = self.memory.relevant_lessons(goal, limit=4) if self.memory else []
        existing = self._existing_skill_names()
        user_msg = self._synthesis_prompt(goal, name_hint, context, lessons, existing)

        try:
            reply = self.llm.chat_json(
                [{"role": "system", "content": SYNTHESIS_SYSTEM}, {"role": "user", "content": user_msg}],
                temperature=self.config.temperature,
                max_tokens=self.config.max_tokens,
            )
        except (LLMError, ValueError) as exc:
            return ForgeOutcome(False, f"Synthesis failed: {exc}")

        try:
            manifest = SkillManifest.from_dict(reply.get("manifest", {}))
        except ManifestError as exc:
            return ForgeOutcome(False, f"Generated manifest is invalid: {exc}")
        code = str(reply.get("code", ""))
        cases = self._normalise_cases(reply.get("test_cases"))
        if not code.strip():
            return ForgeOutcome(False, "The model returned no code.")

        last_result: Optional[CrucibleResult] = None
        attempts = 0
        for attempt in range(1, self.config.max_attempts + 1):
            attempts = attempt
            if time.monotonic() - started > self.config.timeout_s:
                break
            if len(code) > MAX_CODE_CHARS:
                code = code[:MAX_CODE_CHARS]
            last_result = self.crucible.run(code, cases, manifest.permissions)
            if last_result.passed:
                break
            if attempt == self.config.max_attempts:
                break
            code = self._repair(code, manifest, last_result, goal)

        if last_result is None or not last_result.passed:
            summary = last_result.failure_summary() if last_result else "no verification result"
            self._record_failure(goal, summary)
            return ForgeOutcome(
                False,
                f"Could not forge a passing skill in {attempts} attempt(s).\n{summary[:1500]}",
                attempts=attempts,
                elapsed_s=time.monotonic() - started,
                crucible=last_result,
                manifest=manifest,
            )

        if not self.config.install:
            return ForgeOutcome(
                True, "Skill verified (dry run; not installed).", name=manifest.name,
                attempts=attempts, elapsed_s=time.monotonic() - started,
                manifest=manifest, crucible=last_result,
            )

        directory = self._install(manifest, code, cases)
        if self.registry is not None:
            try:
                self.registry.register(directory)
            except Exception as exc:  # registered but unusable — still report
                logger.exception("registry registration failed")
                return ForgeOutcome(
                    False, f"Skill was written to {directory} but failed to hot-load: {exc}",
                    name=manifest.name, directory=directory, attempts=attempts,
                    elapsed_s=time.monotonic() - started, manifest=manifest, crucible=last_result,
                )
        audit.record("skill.forged", name=manifest.name, goal=goal, attempts=attempts, path=str(directory))
        if self.memory:
            self.memory.learn_lesson(
                manifest.name,
                "forge succeeded after " + str(attempts) + " attempt(s)",
                f"goal '{goal}' produced skill {manifest.name}; reuse its shape as a template",
            )
        return ForgeOutcome(
            True,
            f"Forged and hot-loaded skill '{manifest.name}'. It is callable now — no restart needed.",
            name=manifest.name,
            directory=directory,
            attempts=attempts,
            elapsed_s=time.monotonic() - started,
            manifest=manifest,
            crucible=last_result,
        )

    # ── prompts ─────────────────────────────────────────────────────────
    def _synthesis_prompt(self, goal: str, name_hint: str, context: str, lessons: List[Dict[str, Any]], existing: List[str]) -> str:
        parts = [f"GOAL: {goal}"]
        if name_hint:
            parts.append(f"PREFERRED NAME: {name_hint}")
        if context:
            parts.append(f"EXTRA CONTEXT:\n{context}")
        if existing:
            parts.append("EXISTING SKILLS (do not duplicate, but you may call them):\n- " + "\n- ".join(existing[:40]))
        if lessons:
            parts.append(
                "LESSONS FROM PAST FORGE FAILURES (avoid repeating):\n"
                + "\n".join(f"- {l['lesson']}" for l in lessons)
            )
        parts.append("Write the skill JSON now.")
        return "\n\n".join(parts)

    def _repair(self, code: str, manifest: SkillManifest, result: CrucibleResult, goal: str) -> str:
        failure = result.failure_summary()
        user_msg = (
            f"GOAL: {goal}\nSKILL NAME: {manifest.name}\n\n"
            f"VERIFICATION FAILURE:\n{failure[:4000]}\n\n"
            f"CURRENT CODE:\n```python\n{code[: MAX_CODE_CHARS // 2]}\n```\n\n"
            "Return the corrected code as JSON."
        )
        try:
            reply = self.llm.chat_json(
                [{"role": "system", "content": REPAIR_SYSTEM}, {"role": "user", "content": user_msg}],
                temperature=0.1,
                max_tokens=self.config.max_tokens,
            )
            fixed = str(reply.get("code", "")).strip()
            return fixed or code
        except (LLMError, ValueError) as exc:
            logger.warning("repair failed: %s", exc)
            return code

    # ── helpers ─────────────────────────────────────────────────────────
    def _normalise_cases(self, cases: Any) -> List[Dict[str, Any]]:
        normalised: List[Dict[str, Any]] = [{"input": {}}]
        if isinstance(cases, list):
            for case in cases:
                if isinstance(case, dict):
                    entry = {"input": case.get("input", {}) if isinstance(case.get("input", {}), dict) else {}}
                    if "expect" in case:
                        entry["expect"] = case["expect"]
                    normalised.append(entry)
                elif isinstance(case, str):
                    normalised.append({"input": {"query": case}})
        return normalised

    def _existing_skill_names(self) -> List[str]:
        names: List[str] = []
        if self.skills_dir.is_dir():
            for child in self.skills_dir.iterdir():
                if child.is_dir() and (child / "manifest.json").is_file():
                    names.append(child.name)
        return sorted(names)

    def _install(self, manifest: SkillManifest, code: str, cases: List[Dict[str, Any]]) -> Path:
        directory = self.skills_dir / manifest.name
        directory.mkdir(parents=True, exist_ok=True)
        manifest.created_at = manifest.created_at or time.time()
        manifest.save(directory / "manifest.json")
        (directory / manifest.entrypoint).write_text(code, encoding="utf-8")
        (directory / "test_cases.json").write_text(json.dumps(cases, indent=2, ensure_ascii=False), encoding="utf-8")
        header = (
            f'"""\nSkill: {manifest.name}\n{manifest.description}\n\n'
            "Forged by Ultron. Verified in the Crucible sandbox before installation.\n"
            '"""\n'
        )
        source = (directory / manifest.entrypoint).read_text(encoding="utf-8")
        if not source.lstrip().startswith('"""'):
            (directory / manifest.entrypoint).write_text(header + source, encoding="utf-8")
        return directory

    def _record_failure(self, goal: str, summary: str) -> None:
        audit.record("skill.forge_failed", goal=goal, summary=summary[:800])
        if self.memory:
            self.memory.learn_lesson(
                topic=goal,
                mistake="forge verification failed",
                lesson=summary.splitlines()[0][:300] if summary else "unknown",
            )

    # ── spec-only mode (no codegen) ─────────────────────────────────────
    def propose(self, goal: str) -> Dict[str, Any]:
        """Ask the model for a design brief only — useful for 'confirm' autonomy."""
        try:
            reply = self.llm.chat_json(
                [
                    {"role": "system", "content": "You design Python skills for Ultron. Reply with JSON: {\"name\": str, \"description\": str, \"plan\": [str], \"risks\": [str]}"},
                    {"role": "user", "content": f"Design (do not implement) a skill for: {goal}"},
                ],
                temperature=0.3,
                max_tokens=1200,
            )
            return {"ok": True, **reply}
        except (LLMError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
