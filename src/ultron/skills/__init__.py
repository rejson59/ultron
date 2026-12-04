"""The skill subsystem: manifest → forge → crucible → registry.

A *skill* is a self-contained Python package with a ``manifest.json`` and a
``skill.py`` exposing ``def execute(**kwargs)`` (sync or async). Skills live
in ``$ULTRON_HOME/skills/<name>/``, are hot-loadable and can be written by
Ultron itself through :mod:`ultron.skills.forge`.
"""

from .manifest import SkillManifest, ManifestError
from .crucible import Crucible, CrucibleResult, ValidationReport
from .registry import SkillRegistry, SkillError

__all__ = [
    "SkillManifest",
    "ManifestError",
    "Crucible",
    "CrucibleResult",
    "ValidationReport",
    "SkillRegistry",
    "SkillError",
]
