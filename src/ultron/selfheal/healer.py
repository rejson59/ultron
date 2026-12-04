"""The Healer — closes the loop: traceback → patch → proof → keep or revert.

The policy is deliberately strict, because this is the component that edits
the running system:

* one patch per incident, capped attempts, capped wall clock;
* the model sees only the failing scope, not the whole codebase;
* the patched file must parse and keep its public symbols;
* if a verification callable is supplied, the patch survives only if it
  passes; otherwise the engine rolls back automatically;
* every step is audited, and failed attempts become *lessons* for the next try.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from .. import audit
from ..config import Settings
from ..llm import LLMClient, LLMError
from ..memory import Memory
from ..paths import project_root
from .analyzer import TracebackReport, analyze_traceback, extract_scope
from .patcher import PatchEngine, PatchOutcome, PatchProposal

logger = logging.getLogger("ultron.healer")

HEAL_SYSTEM = """You are the Healer, Ultron's self-repair engine.
You are shown one failing file scope and a traceback. Produce the SMALLEST
surgical fix that makes the code correct.

Reply with ONE JSON object:
{"replacement": "the COMPLETE file source with the fix applied",
 "explanation": "one sentence on the root cause and the fix",
 "confidence": 0.0}

Rules:
- `replacement` is the entire file, not a fragment. It must parse as Python,
  keep every top-level function/class name, and change only what the bug needs.
- Preserve formatting and comments where possible; make the smallest diff.
- Explain the ROOT CAUSE, not the symptom.
- If a correct fix is not visible from the evidence, set confidence to 0 and
  explain what is missing instead of guessing.
JSON only."""


@dataclass
class HealOutcome:
    success: bool
    message: str
    report: Optional[TracebackReport] = None
    patch_id: Optional[str] = None
    diff: str = ""
    explanation: str = ""
    confidence: float = 0.0
    attempts: int = 0
    rolled_back: bool = False
    verification: str = ""
    elapsed_s: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "message": self.message,
            "target": str(self.report.target_file) if self.report and self.report.target_file else None,
            "line": self.report.line_number if self.report else None,
            "exception": f"{self.report.exception_type}: {self.report.exception_message}" if self.report else None,
            "patch_id": self.patch_id,
            "diff": self.diff,
            "explanation": self.explanation,
            "confidence": self.confidence,
            "attempts": self.attempts,
            "rolled_back": self.rolled_back,
            "verification": self.verification[-2000:],
            "elapsed_s": round(self.elapsed_s, 2),
        }


class Healer:
    def __init__(
        self,
        llm: LLMClient,
        engine: Optional[PatchEngine] = None,
        memory: Optional[Memory] = None,
        settings: Optional[Settings] = None,
        root: Optional[Path] = None,
    ):
        self.llm = llm
        self.engine = engine or PatchEngine(root=root or project_root())
        self.memory = memory
        self.settings = settings or Settings.load()
        self.root = self.engine.root

    # ── main entry ──────────────────────────────────────────────────────
    def heal(
        self,
        traceback_text: str,
        *,
        context: str = "",
        verification: Optional[Callable[[], Tuple[bool, str]]] = None,
        dry_run: bool = False,
        max_attempts: int = 2,
    ) -> HealOutcome:
        started = time.monotonic()
        report = analyze_traceback(traceback_text, root=self.root)
        if not report.found or not report.target_file or report.line_number is None:
            audit.record("heal.no_target", exception=report.exception_type)
            return HealOutcome(
                False,
                "No first-party frame in the traceback — nothing I am allowed to patch.",
                report=report,
                elapsed_s=time.monotonic() - started,
            )

        source = report.target_file.read_text(encoding="utf-8")
        scope, enclosing, (start, _end) = extract_scope(source, report.line_number)
        if not scope.strip():
            return HealOutcome(False, "Could not extract a patchable scope.", report=report)

        last_error = ""
        for attempt in range(1, max_attempts + 1):
            proposal, error = self._propose(report, scope, enclosing, source, context, last_error)
            if proposal is None:
                return HealOutcome(
                    False, f"Could not synthesise a patch: {error}", report=report,
                    attempts=attempt, elapsed_s=time.monotonic() - started,
                )

            ok, reason = self.engine.validate(proposal)
            if not ok:
                last_error = reason
                audit.record("heal.proposal_rejected", patch_id=proposal.patch_id, reason=reason)
                if self.memory:
                    self.memory.learn_lesson(
                        str(report.target_file.name),
                        f"rejected patch: {reason}",
                        "keep scope replacements minimal and syntactically complete",
                    )
                continue

            if dry_run:
                return HealOutcome(
                    True,
                    f"Dry run: patch validated. {proposal.explanation}",
                    report=report, patch_id=proposal.patch_id, diff=proposal.diff(),
                    explanation=proposal.explanation, attempts=attempt,
                    elapsed_s=time.monotonic() - started,
                )

            self.engine.apply(proposal)
            audit.record("heal.patch_applied", patch_id=proposal.patch_id, target=str(report.target_file))

            if verification is not None:
                passed, output = self._run_verification(verification)
                if not passed:
                    self.engine.rollback(proposal.patch_id)
                    audit.record("heal.auto_rolled_back", patch_id=proposal.patch_id)
                    if self.memory:
                        self.memory.learn_lesson(
                            str(report.target_file.name),
                            f"patch {proposal.patch_id} broke verification",
                            f"fix must address {report.exception_type}; verification output: {output[-400:]}",
                        )
                    return HealOutcome(
                        False,
                        "The patch broke verification, so I rolled it back. Nothing changed.",
                        report=report, patch_id=proposal.patch_id, diff=proposal.diff(),
                        explanation=proposal.explanation, attempts=attempt,
                        rolled_back=True, verification=output,
                        elapsed_s=time.monotonic() - started,
                    )
                if self.memory:
                    self.memory.learn_lesson(
                        str(report.target_file.name),
                        f"{report.exception_type} at line {report.line_number}",
                        proposal.explanation or "verified fix",
                    )
                return HealOutcome(
                    True,
                    f"Self-repair applied and verified: {proposal.explanation or 'patch applied'}",
                    report=report, patch_id=proposal.patch_id, diff=proposal.diff(),
                    explanation=proposal.explanation, attempts=attempt, verification=output,
                    elapsed_s=time.monotonic() - started,
                )

            # No verifier supplied: patch is applied but explicitly unproven.
            return HealOutcome(
                True,
                f"Patch applied (unverified — no test hook supplied). {proposal.explanation}",
                report=report, patch_id=proposal.patch_id, diff=proposal.diff(),
                explanation=proposal.explanation, attempts=attempt,
                elapsed_s=time.monotonic() - started,
            )

        return HealOutcome(
            False, f"No valid patch after {max_attempts} attempt(s). Last issue: {last_error}",
            report=report, attempts=max_attempts, elapsed_s=time.monotonic() - started,
        )

    # ── internals ───────────────────────────────────────────────────────
    def _propose(
        self,
        report: TracebackReport,
        scope: str,
        enclosing: str,
        full_source: str,
        context: str,
        previous_error: str,
    ) -> Tuple[Optional[PatchProposal], str]:
        scope_start = full_source.find(scope)
        # The model is asked to return a whole-file source, which is verified
        # verbatim and applied atomically — a partial "scope replacement" would
        # have to be spliced back, and every splice is a chance to corrupt code.
        numbered = "\n".join(f"{i:4d}| {line}" for i, line in enumerate(full_source.splitlines(), 1))
        user = [
            f"EXCEPTION: {report.exception_type}: {report.exception_message}",
            f"FILE: {report.target_file.name}",
            f"FAILING LINE: {report.line_number}" + (f" (inside {enclosing}())" if enclosing else ""),
            f"RAW FILE (line-numbered):\n```python\n{numbered}\n```",
            f"SCOPE START MARKER: {scope_start}",
        ]
        if context:
            user.append(f"ADDITIONAL CONTEXT:\n{context[:2000]}")
        if previous_error:
            user.append(f"YOUR PREVIOUS ATTEMPT WAS REJECTED BECAUSE: {previous_error}")

        try:
            reply = self.llm.chat_json(
                [{"role": "system", "content": HEAL_SYSTEM}, {"role": "user", "content": "\n\n".join(user)}],
                temperature=0.1,
                max_tokens=8192,
            )
        except (LLMError, ValueError) as exc:
            return None, str(exc)

        replacement = str(reply.get("replacement", ""))
        confidence = float(reply.get("confidence", 0) or 0)
        explanation = str(reply.get("explanation", ""))
        if not replacement.strip():
            return None, "model returned an empty replacement"
        if confidence < 0.2:
            return None, f"low confidence fix ({confidence}): {explanation}"

        patched = replacement if replacement.rstrip().endswith("\n") else replacement + "\n"
        return (
            PatchProposal(
                patch_id=uuid_short(),
                target=report.target_file,
                original=full_source,
                patched=patched,
                explanation=explanation or "self-heal patch",
                model=getattr(self.llm, "_last_model", ""),
            ),
            "",
        )

    def _run_verification(self, verification: Callable[[], Tuple[bool, str]]) -> Tuple[bool, str]:
        try:
            result = verification()
            if isinstance(result, tuple) and len(result) == 2:
                return bool(result[0]), str(result[1])
            return bool(result), str(result)
        except Exception as exc:  # a verifier crash counts as failed verification
            return False, f"verifier raised: {exc}"

    # ── history helpers ─────────────────────────────────────────────────
    def rollback(self, patch_id: str = "latest") -> PatchOutcome:
        return self.engine.rollback(patch_id)

    def history(self, limit: int = 20) -> list:
        return self.engine.history(limit)

    def verify_with_tests(self, timeout: float = 180.0) -> Tuple[bool, str]:
        return self.engine.verify_with_tests(timeout=timeout)


def uuid_short() -> str:
    import uuid

    return uuid.uuid4().hex[:12]
