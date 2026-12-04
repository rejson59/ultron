"""Skill manifests: the contract between Ultron and its own extensions."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")


class ManifestError(ValueError):
    """Raised when a manifest is malformed."""


@dataclass
class SkillManifest:
    name: str
    description: str = ""
    version: str = "1.0.0"
    entrypoint: str = "skill.py"
    triggers: List[str] = field(default_factory=list)
    aliases: List[str] = field(default_factory=list)
    parameters: Dict[str, Any] = field(default_factory=lambda: {"type": "OBJECT", "properties": {}, "required": []})
    permissions: Dict[str, Any] = field(default_factory=lambda: {"network": True, "files": "sandbox", "subprocess": False})
    tags: List[str] = field(default_factory=list)
    author: str = "ultron-forge"
    created_at: float = 0.0
    active: bool = True

    # ── (de)serialisation ───────────────────────────────────────────────
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SkillManifest":
        if not isinstance(data, dict):
            raise ManifestError("Manifest must be a JSON object.")
        name = str(data.get("name", "")).strip()
        if not _NAME_RE.match(name):
            raise ManifestError(
                f"Invalid skill name {name!r}: use lowercase snake_case starting with a letter (2-49 chars)."
            )
        params = data.get("parameters") or {"type": "OBJECT", "properties": {}, "required": []}
        if not isinstance(params, dict) or params.get("type") not in (None, "OBJECT"):
            raise ManifestError("parameters must be a JSON-schema OBJECT description.")
        perms = data.get("permissions") or {}
        perms = {"network": bool(perms.get("network", True)), "files": perms.get("files", "sandbox"), "subprocess": bool(perms.get("subprocess", False))}
        known = {f for f in cls.__dataclass_fields__}
        unknown = set(data) - known
        manifest = cls(
            name=name,
            description=str(data.get("description", "")).strip(),
            version=str(data.get("version", "1.0.0")),
            entrypoint=str(data.get("entrypoint", "skill.py")),
            triggers=[str(t) for t in data.get("triggers", []) if str(t).strip()],
            aliases=[str(a) for a in data.get("aliases", []) if str(a).strip()],
            parameters=params,
            permissions=perms,
            tags=[str(t) for t in data.get("tags", [])],
            author=str(data.get("author", "ultron-forge")),
            created_at=float(data.get("created_at", 0.0) or 0.0),
            active=bool(data.get("active", True)),
        )
        if unknown:
            # tolerate extra keys (forward compatible) but surface them
            manifest._extra = {k: data[k] for k in unknown}  # type: ignore[attr-defined]
        if not manifest.description:
            raise ManifestError("A skill needs a description — it is how the model decides to call it.")
        return manifest

    @classmethod
    def load(cls, path: Path) -> "SkillManifest":
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ManifestError(f"Manifest not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ManifestError(f"Manifest is not valid JSON ({path}): {exc}") from exc
        return cls.from_dict(data)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "entrypoint": self.entrypoint,
            "triggers": self.triggers,
            "aliases": self.aliases,
            "parameters": self.parameters,
            "permissions": self.permissions,
            "tags": self.tags,
            "author": self.author,
            "created_at": self.created_at,
            "active": self.active,
        }

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")

    # ── presentation ────────────────────────────────────────────────────
    def tool_declaration(self) -> Dict[str, Any]:
        """An OpenAI-style function declaration for tool-calling models."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": f"[Ultron skill] {self.description}",
                "parameters": self.parameters,
            },
        }

    def trigger_match(self, text: str) -> float:
        """Crude 0..1 score for routing a free-text request to this skill."""
        text_l = (text or "").lower()
        if not text_l:
            return 0.0
        score = 0.0
        for phrase in [self.name.replace("_", " "), *self.triggers, *self.aliases]:
            p = phrase.lower().strip()
            if p and p in text_l:
                score = max(score, min(1.0, 0.55 + len(p) / 60))
        name_words = set(self.name.split("_")) | set(re.findall(r"[a-z]{3,}", self.description.lower()))
        words = set(re.findall(r"[a-z]{3,}", text_l))
        overlap = len(name_words & words)
        if overlap:
            score = max(score, 0.25 + 0.1 * overlap)
        return score
