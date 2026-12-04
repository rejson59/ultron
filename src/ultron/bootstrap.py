"""One place that assembles a running Ultron.

CLI, GUI, the local HTTP API and tests all build the same object graph; if
they each wired it themselves they would drift. ``build_ultron`` returns a
bundle and owns nothing the caller cannot close.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .agent import Agent
from .config import Settings
from .llm import LLMClient
from .memory import Memory
from .paths import ensure_state_dirs, user_skills_dir
from .selfheal.healer import Healer
from .skills.forge import Forge
from .skills.registry import SkillRegistry


@dataclass
class Ultron:
    settings: Settings
    llm: LLMClient
    memory: Memory
    registry: SkillRegistry
    forge: Forge
    healer: Healer
    agent: Agent

    def close(self) -> None:
        try:
            self.llm.close()
        finally:
            self.memory.close()

    def __enter__(self) -> "Ultron":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def build_ultron(
    settings: Optional[Settings] = None,
    *,
    skills_dirs=None,
    emit=None,
) -> Ultron:
    """Wire a complete Ultron. Skills load from $ULTRON_HOME/skills by default."""
    ensure_state_dirs()
    settings = settings or Settings.load()
    llm = LLMClient(settings)
    memory = Memory()
    registry = SkillRegistry(skills_dirs or [user_skills_dir()])
    registry.discover()
    forge = Forge(llm, memory=memory, registry=registry)
    healer = Healer(llm, memory=memory, settings=settings)
    agent = Agent(settings, llm, registry, memory, forge, healer, emit=emit)
    return Ultron(settings, llm, memory, registry, forge, healer, agent)
