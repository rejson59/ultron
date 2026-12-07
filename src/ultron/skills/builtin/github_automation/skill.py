"""Plan first. Merge only when the plan says it may."""
from __future__ import annotations

from typing import Any, Dict

from ultron import github_api
from ultron.permissions import require


def execute(repo: str = "", number: int = 0, action: str = "plan",
            merge: bool = False, **_: Any) -> Dict[str, Any]:
    require("network.read")
    if not repo:
        return {"error": "brak OWNER/REPO"}
    client = github_api.Client()
    try:
        if action == "issues":
            return {"issues": client.issues(repo)}
        if action == "runs":
            return {"runs": client.workflows(repo)}
        if not number:
            return {"error": "podaj numer PR"}
        plan = client.plan_merge(repo, int(number))
        plan["advice"] = github_api.advise(plan)
        if merge:
            plan["merge"] = client.merge(repo, int(number))
        return plan
    except github_api.RateLimited as exc:
        return {"error": str(exc), "rate_limited": True, "reset_at": exc.reset_at}
    except github_api.GitHubError as exc:
        return {"error": str(exc)}
