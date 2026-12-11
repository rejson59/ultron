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
from .paths import builtin_skills_dir, ensure_state_dirs, user_skills_dir
from .selfheal.healer import Healer
from .skills.forge import Forge
from .plugins import PluginAwareRegistry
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


# The most recently built instance. Skills that need the host environment (the
# Android bridge, for one) reach it through here rather than through a global
# import cycle.
current_ultron: Optional["Ultron"] = None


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
    # Built-ins first, so a user skill with the same name shadows it rather
    # than being overwritten by an update.
    if skills_dirs:
        registry = SkillRegistry(skills_dirs)
    else:
        # A switch in the plugins list has to mean "not offered", not "hidden
        # from a list": this registry simply never discovers it.
        registry = PluginAwareRegistry([builtin_skills_dir(), user_skills_dir()])
    registry.discover()
    forge = Forge(llm, memory=memory, registry=registry)
    healer = Healer(llm, memory=memory, settings=settings)
    agent = Agent(settings, llm, registry, memory, forge, healer, emit=emit)
    instance = Ultron(settings, llm, memory, registry, forge, healer, agent)
    global current_ultron
    current_ultron = instance
    return instance
    return instance
