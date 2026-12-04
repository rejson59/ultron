"""Ultron's own module loader.

Why this exists instead of ``importlib.util.spec_from_file_location``:
forged skills are rewritten in place (same path, often within the same
filesystem timestamp tick). The stock SourceFileLoader relies on
``(path, mtime)`` for bytecode invalidation, so a skill re-forged or healed
seconds later can silently execute its *previous* compiled body — verified
one behaviour, run another. That is unacceptable for self-modifying code.

Ultron therefore executes skills from source text it just read, compiles it
in memory, and never consults ``__pycache__`` for skill modules.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

COUNTER = {"n": 0}


def load_module_from_source(path: Path, module_name: str) -> types.ModuleType:
    """Compile and execute ``path`` fresh, bypassing bytecode caches."""
    path = Path(path)
    source = path.read_text(encoding="utf-8")
    COUNTER["n"] += 1
    unique_name = f"{module_name}_{COUNTER['n']}"
    code = compile(source, str(path), "exec")
    module = types.ModuleType(unique_name)
    module.__file__ = str(path)
    module.__dict__["__builtins__"] = __builtins__
    sys.modules[unique_name] = module
    try:
        exec(code, module.__dict__)
    except Exception:
        sys.modules.pop(unique_name, None)
        raise
    return module


def purge_module_names(prefix: str) -> None:
    """Remove every module whose name starts with ``prefix`` from sys.modules."""
    for name in [n for n in sys.modules if n == prefix or n.startswith(prefix + "_")]:
        sys.modules.pop(name, None)
