"""Self-healing: Ultron diagnoses its own tracebacks and patches its own code."""

from .analyzer import TracebackReport, analyze_traceback, extract_scope
from .patcher import PatchEngine, PatchOutcome, PatchProposal
from .healer import Healer, HealOutcome

__all__ = [
    "TracebackReport",
    "analyze_traceback",
    "extract_scope",
    "PatchEngine",
    "PatchOutcome",
    "PatchProposal",
    "Healer",
    "HealOutcome",
]
