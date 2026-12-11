"""Plugins: the skills on this machine, and which of them are switched on.

A "skill" here is a folder with a `manifest.json` and an entrypoint. The
registry already discovers them, executes them and hot-loads a new version
without a restart. What it never had was a place to answer three questions a
person asks the moment they have more than three of them:

* what is installed, and where did it come from;
* switch this one off — I do not want it offered as a tool;
* delete this one — I do not want it on the disk.

That is the whole of this module. It is not a second registry: `SkillRegistry`
stays the authority on what exists. This sits beside it and decides what is
*offered*, and keeps that decision in a file so it survives a restart.

Two design choices worth stating, because both are the kind that look wrong
until they bite:

* **A disabled skill is not loaded, not merely hidden.** Hiding it from the GUI
  list while the agent still gets the tool would be a switch that lies. The
  registry is told to skip it, so the model never sees the name and a call
  cannot arrive by accident.

* **Disabling never touches the skill's files.** The state lives in
  `~/.ultron/plugins.json`, so a skill that comes with the package can be
  switched off without editing the install — the next upgrade must not resurrect
  it, and an uninstall must not need root.

Deleting is a different thing and is allowed only for skills in the user
directory. A built-in is shipped code: removing it would be undone by the next
update, and "it came back by itself" is the worst bug report to receive.
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import audit
from .paths import ultron_home, user_skills_dir
from .skills.registry import SkillRegistry

STATE_FILE = "plugins.json"


def state_path() -> Path:
    return ultron_home() / STATE_FILE


# ── the state file ───────────────────────────────────────────────────────
def _load() -> Dict[str, Any]:
    path = state_path()
    if not path.is_file():
        return {"disabled": {}, "removed_builtin": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # A corrupt file must not take the app down with it. Starting from
        # "everything enabled" is the recoverable direction: the alternative is
        # a machine where no skill loads and nothing says why.
        return {"disabled": {}, "removed_builtin": {}}
    if not isinstance(data, dict):
        return {"disabled": {}, "removed_builtin": {}}
    data.setdefault("disabled", {})
    data.setdefault("removed_builtin", {})
    return data


def _save(data: Dict[str, Any]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    # Written to a temporary file and moved into place: a crash halfway through
    # must not leave a half-written state that silently enables everything.
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def disabled_names() -> List[str]:
    return sorted(_load()["disabled"])


def is_disabled(name: str) -> bool:
    return name in _load()["disabled"]


# ── discovery that respects the state ────────────────────────────────────
@dataclass
class Plugin:
    """One skill, as this module sees it."""

    name: str
    version: str
    description: str
    directory: Path
    builtin: bool
    enabled: bool
    removed: bool = False

    @property
    def kind(self) -> str:
        return "builtin" if self.builtin else "user"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "kind": self.kind,
            "enabled": self.enabled,
            "removed": self.removed,
            "path": str(self.directory),
        }


def _roots() -> List[Path]:
    from .paths import builtin_skills_dir

    return [builtin_skills_dir(), user_skills_dir()]


def _scan() -> List[Plugin]:
    """Every skill folder on disk, including disabled ones.

    `SkillRegistry.discover` cannot be used here: it reports what is *active*,
    and this list has to show what is switched off too, or there is no way to
    switch it back on.
    """
    from .skills.manifest import ManifestError, SkillManifest

    state = _load()
    disabled = state["disabled"]
    seen: Dict[str, Plugin] = {}

    for root in _roots():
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
            except (ManifestError, OSError):
                continue
            builtin = root == _roots()[0]
            # A user skill shadows a built-in of the same name, exactly as the
            # registry resolves it — the later root wins.
            seen[manifest.name] = Plugin(
                name=manifest.name,
                version=manifest.version,
                description=manifest.description,
                directory=child,
                builtin=builtin,
                enabled=manifest.name not in disabled,
            )
    return sorted(seen.values(), key=lambda p: p.name)


def list_plugins() -> List[Plugin]:
    return _scan()


def summary() -> Dict[str, Any]:
    plugins = _scan()
    return {
        "total": len(plugins),
        "enabled": sum(1 for p in plugins if p.enabled),
        "disabled": sum(1 for p in plugins if not p.enabled),
        "builtin": sum(1 for p in plugins if p.builtin),
        "user": sum(1 for p in plugins if not p.builtin),
        "plugins": [p.to_dict() for p in plugins],
    }


# ── switching ────────────────────────────────────────────────────────────
def set_enabled(name: str, enabled: bool) -> Dict[str, Any]:
    """Turn a skill on or off. Does not touch the skill's files."""
    known = {p.name for p in _scan()}
    if name not in known:
        return {"ok": False, "error": f"no such plugin: {name}"}

    data = _load()
    reason = ""
    if enabled:
        data["disabled"].pop(name, None)
    else:
        reason = time.strftime("%Y-%m-%dT%H:%M:%S")
        data["disabled"][name] = {"since": reason}
    _save(data)
    audit.record("plugin.toggled", name=name, enabled=enabled)
    return {"ok": True, "name": name, "enabled": enabled, "plugins": summary()}


def remove(name: str) -> Dict[str, Any]:
    """Delete a user skill. A built-in cannot be deleted, only disabled.

    The refusal is the point: a built-in lives inside the package, so deleting
    it is either impossible (read-only install) or a change the next upgrade
    undoes, and the person then has a skill they thought they had removed.
    """
    plugins = {p.name: p for p in _scan()}
    plugin = plugins.get(name)
    if plugin is None:
        return {"ok": False, "error": f"no such plugin: {name}"}
    if plugin.builtin:
        return {
            "ok": False,
            "builtin": True,
            "error": (
                f"{name} ships with Ultron and cannot be deleted — "
                "switch it off instead, and it stays off across upgrades"
            ),
        }
    # Refuse anything outside the user directory on principle. `_scan` only
    # walks the two roots, so this cannot currently happen; it is the check that
    # keeps it true if the roots ever change.
    user_root = user_skills_dir().resolve()
    target = plugin.directory.resolve()
    if user_root not in target.parents:
        return {"ok": False, "error": f"refusing to delete outside {user_root}: {target}"}

    shutil.rmtree(target)
    data = _load()
    data["disabled"].pop(name, None)
    _save(data)
    audit.record("plugin.removed", name=name, path=str(target))
    return {"ok": True, "name": name, "removed": True, "plugins": summary()}


# ── a registry that honours the switches ─────────────────────────────────
class PluginAwareRegistry(SkillRegistry):
    """A `SkillRegistry` that does not discover what has been switched off.

    Subclassing rather than filtering call sites is deliberate: the agent asks
    the registry three different ways (`list()`, `execute()`, the tool
    catalogue), and a filter at each of them is three places to forget. Here
    the switch is applied once, where discovery happens.
    """

    def discover(self) -> Dict[str, Any]:  # type: ignore[override]
        found = super().discover()
        off = set(disabled_names())
        if off:
            with self._lock:
                for name in list(self._skills):
                    if name in off:
                        self._skills.pop(name, None)
                found = dict(self._skills)
        return found


def registry() -> PluginAwareRegistry:
    """The registry the CLI and the window should use."""
    from .paths import builtin_skills_dir

    return PluginAwareRegistry([builtin_skills_dir(), user_skills_dir()])


def enabled_count() -> int:
    return sum(1 for p in _scan() if p.enabled)


def describe_for_prompt() -> str:
    """One line for the system prompt: what is switched off.

    The agent is told, because a model that sees a skill missing and is not told
    why will try to explain it — and invent a reason.
    """
    off = disabled_names()
    if not off:
        return ""
    return "plugins switched off by the user: " + ", ".join(off)


def state_for_tests() -> Optional[Path]:
    """The state file, or None when none exists. For assertions, not behaviour."""
    path = state_path()
    return path if path.is_file() else None
