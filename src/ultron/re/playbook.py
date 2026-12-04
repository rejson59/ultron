"""The reverse-engineering playbook.

This is the part distilled from studying REA: reverse engineering is not
"run a decompiler". It is a disciplined investigation that produces
**evidence**, a **reconstruction** and a **verification**. The playbook is
both documentation and the prompt that Ultron uses when it plans an
investigation, so the model follows the same method instead of guessing.

Rules that matter (and where most clones fail):

1. One question per pass. "How does X work?" is decomposed into verifiable
   sub-questions, each with an expected observation.
2. Evidence or it didn't happen. Every claim carries: what was inspected,
   what was observed, and the limits of the method.
3. Separate *observation* from *inference*. Mark anything not directly seen
   as an assumption to be tested.
4. Reconstruct, then verify against N captured cases (original system vs
   your reimplementation), not against your intuition.
5. Ethical scope: only software you own or are authorised to analyse.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

# The REA tool families we know about, described so the model can choose.
REA_TOOLS: Dict[str, str] = {
    "analyze_javascript_application": "Static analysis of a JS/Electron app directory or ASAR: modules, imports, Electron main/preload/renderer boundaries.",
    "analyze_native_function": "Decompile / disassemble a function in a native binary (PE/ELF/Mach-O) using Hopper, Ghidra or IDA as the provider.",
    "inspect_artifact": "Identify and inventory an opaque artifact: file format, headers, sections, embedded resources.",
    "extract_artifact": "Extract embedded payloads or resources by byte range from an artifact.",
    "inspect_analysis_view": "Read recorded Evidence (bundle) with filters, offsets and paging.",
    "inspect_playwright_trace": "Offline analysis of a recorded browser trace: actions, console, network.",
    "capture_process_scenario": "Record a live process scenario (Linux desktop, owned process) for replay.",
    "binary_session": "Open a session against a binary, list providers and available operations.",
}


@dataclass
class InvestigationBrief:
    target: str
    question: str
    scope: str = ""
    constraints: List[str] = field(default_factory=lambda: [
        "I own this software or am authorised to analyse it.",
        "Analysis is local; findings stay in this workspace.",
    ])

    def render(self) -> str:
        lines = [f"TARGET: {self.target}", f"QUESTION: {self.question}"]
        if self.scope:
            lines.append(f"SCOPE: {self.scope}")
        if self.constraints:
            lines.append("CONSTRAINTS:\n" + "\n".join(f"- {c}" for c in self.constraints))
        return "\n".join(lines)


PLAYBOOK = """REA-STYLE INVESTIGATION PROTOCOL
=================================

Phase 0 — Frame
  State the concrete question and what evidence would answer it.
  Decompose into sub-questions; rank by information gain per effort.
  Name the target type: web/JS/Electron, native binary, .NET, Android, firmware,
  artifact/container, recorded runtime trace.

Phase 1 — Map
  Inventory before interpreting: entry points, modules, IPC boundaries,
  exported symbols, strings, resources, network endpoints.
  Record inventory as evidence with byte offsets / file names / line numbers.

Phase 2 — Trace
  Follow one path end to end that answers one sub-question.
  Prefer static mapping first; add dynamic tracing only when static is ambiguous.
  At every hop record: what was observed, how, and what remains unknown.

Phase 3 — Evidence ledger
  Each finding is a record: {claim, evidence_kind, evidence_ref, confidence,
  limitations}. Never promote an inference to a claim without an observation.

Phase 4 — Reconstruct
  Write a clean-room implementation from the evidence ledger only.
  Cite the evidence record beside each non-obvious line.
  Keep the original's externally observable behaviour; drop its internals.

Phase 5 — Verify
  Build a corpus of N captured cases (inputs → original outputs).
  Run your reconstruction over the whole corpus and diff.
  A reconstruction is "done" only at 100% agreement, with the corpus shipped
  as tests. Report any case where you cannot match, and why.

Phase 6 — Report
  Deliver: question, answer, evidence ledger, reconstruction diff, test corpus
  results, unknowns, and the limits of each method used.
"""


def render_playbook() -> str:
    return PLAYBOOK.strip()


def build_investigation_prompt(brief: InvestigationBrief, available_tools: Optional[List[str]] = None) -> str:
    tools_section = ""
    if available_tools:
        described = [f"- {name}: {REA_TOOLS.get(name, 'server-provided tool')}" for name in available_tools]
        tools_section = "AVAILABLE REA TOOLS:\n" + "\n".join(described)
    else:
        tools_section = "AVAILABLE REA TOOLS:\n- " + "\n- ".join(f"{k}: {v}" for k, v in REA_TOOLS.items())

    return f"""{PLAYBOOK}

{tools_section}

BRIEF
-----
{brief.render()}

PRODUCE
-------
1. A numbered list of sub-questions, each with the tool you would use and the
   observation that would confirm or refute it.
2. The first action to take, as an exact tool call (tool name + JSON arguments).
3. What evidence format you will return after each step.

Do not speculate about implementation details before Phase 2 produces evidence.
"""
