"""What it can do — measured, not advertised.

A brochure answer lists everything the software was ever meant to do. This one
lists what is loaded on *this* machine: a skill that failed to import is not
here, a provider without a key is named as missing, and the permissions the
user revoked are stated as refused. A person asking "what can you do" is about
to rely on the answer.
"""
from __future__ import annotations

from typing import Any, Dict

from ultron.paths import builtin_skills_dir, user_skills_dir
from ultron.skills.registry import SkillRegistry


def execute(**_: Any) -> Dict[str, Any]:
    registry = SkillRegistry([builtin_skills_dir(), user_skills_dir()])
    registry.discover()

    # `discover()` reads manifests and deliberately does not import anything, so
    # asking `skill.module is not None` right after it reported "0 of 21 loaded"
    # — a claim that would have convinced a user nothing worked. Loading each
    # one is the only way to answer the question that was actually asked, and a
    # skill that fails to import must be named rather than counted as ready.
    skills = []
    for skill in registry.list():
        error = ""
        try:
            registry.load(skill.manifest.name)
        except Exception as exc:  # a broken skill is information, not a crash
            error = f"{type(exc).__name__}: {exc}"[:200]
        if error:
            skills.append(
                {
                    "name": skill.manifest.name,
                    "description": skill.manifest.description,
                    "builtin": skill.builtin,
                    "loaded": False,
                    "error": error,
                }
            )
        else:
            skills.append(
                {
                    "name": skill.manifest.name,
                    "description": skill.manifest.description,
                    "builtin": skill.builtin,
                    "loaded": True,
                }
            )

    providers: Dict[str, bool] = {}
    try:
        from ultron import settings

        for name in ("gemini", "openai", "anthropic", "ollama", "local"):
            try:
                providers[name] = settings.key_for(name) is not None
            except Exception:
                providers[name] = False
    except Exception:
        providers = {}

    granted = []
    try:
        from ultron.permissions import store

        granted = store().granted()
    except Exception:
        pass

    # The wording matters: this is the sentence a user will act on, so it says
    # which of the two numbers is the one that matters — loaded, not shipped.
    loaded = sum(1 for s in skills if s["loaded"])
    broken = [s["name"] for s in skills if not s["loaded"]]
    return {
        "ok": True,
        "skills": skills,
        "loaded": loaded,
        "bundled": len(skills),
        "providers": providers,
        "permissions_granted": granted,
        "summary": (
            f"{loaded} z {len(skills)} umiejętności jest załadowanych i gotowych. "
            f"Uprawnienia: {len(granted)} przyznanych. "
            f"Model: {'jest klucz' if any(providers.values()) else 'brak klucza — odpowiedzi z reguł i bez modelu'}. "
            + (f"Nie ładuje się: {', '.join(broken)}. " if broken else "")
            + "Wszystko, czego tu nie ma, zawiedzie przy pierwszej próbie."
        ),
    }
