"""Talk to GitHub without a CLI, and without pretending a token is a password.

Brahma has ``github-automation``. The automation part is easy to write and hard
to make safe: a helper that runs ``gh pr create`` for you will, one day, put a
token in a command line where ``ps`` can read it, or merge a pull request whose
checks are still running.

So this module is a small, explicit client over the REST API, and the decisions
it makes are the useful part:

* **The token goes in a header, never in a URL.** A token in a URL is in the
  server log, the proxy log, and any ``Referer`` the response might echo.
* **Nothing is merged while checks are pending.** :func:`merge` refuses, and
  names what is still running. That refusal is the whole reason to have the
  function rather than a shell command.
* **A rate limit is reported as a rate limit**, with the reset time, not as a
  generic 403 — because 403 is also "no permission", and the two need different
  answers.
* **Pagination is explicit**: the caller says how many pages, and the code does
  not silently fetch ten.

It reads and acts; it does not decide. ``plan_merge`` says what *would* happen,
so a person can see the reasoning before anything is merged.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

API = "https://api.github.com"
USER_AGENT = "Ultron/0.5 (+local assistant)"

#: Check states that mean "do not merge yet". `neutral` and `skipped` are not in
#: here on purpose: a skipped job is a decision by the repository, not a wait.
PENDING_STATES = {"queued", "in_progress", "pending", "requested", "waiting"}
FAILED_STATES = {"failure", "failed", "cancelled", "timed_out", "action_required", "error"}


class GitHubError(RuntimeError):
    """A request failed; the message says which kind of failure."""


class RateLimited(GitHubError):
    """The API quota is gone. ``reset_at`` says when it comes back."""

    def __init__(self, message: str, reset_at: Optional[float] = None):
        super().__init__(message)
        self.reset_at = reset_at


@dataclass
class Check:
    name: str
    status: str = ""
    conclusion: str = ""
    url: str = ""

    @property
    def state(self) -> str:
        """One word: what a reviewer would say about this check."""
        value = (self.conclusion or self.status or "").lower()
        if value in PENDING_STATES or self.status.lower() in PENDING_STATES:
            return "pending"
        if value in FAILED_STATES:
            return "failed"
        if value in ("success", "neutral", "skipped", "completed"):
            return "ok"
        return value or "unknown"

    def to_dict(self) -> Dict[str, Any]:
        payload = {"name": self.name, "status": self.status,
                   "conclusion": self.conclusion, "state": self.state}
        if self.url:
            payload["url"] = self.url
        return payload


@dataclass
class PullRequest:
    number: int
    title: str = ""
    state: str = ""
    draft: bool = False
    mergeable: Optional[bool] = None
    head: str = ""
    base: str = ""
    checks: List[Check] = field(default_factory=list)
    url: str = ""

    def to_dict(self) -> Dict[str, Any]:
        payload = {
            "number": self.number, "title": self.title, "state": self.state,
            "draft": self.draft, "mergeable": self.mergeable,
            "head": self.head, "base": self.base,
            "checks": [c.to_dict() for c in self.checks],
            "url": self.url,
        }
        return payload

    def blocking(self) -> Tuple[List[Check], List[Check]]:
        """(still running, failed) — what stops a merge, split by reason."""
        pending = [c for c in self.checks if c.state == "pending"]
        failed = [c for c in self.checks if c.state == "failed"]
        return pending, failed


# ── the client ────────────────────────────────────────────────────────
class Client:
    """A GitHub REST client that does not need `gh` installed."""

    def __init__(self, token: Optional[str] = None, *, api: Optional[str] = None,
                 timeout: float = 20.0, sleep=time.sleep):
        self.token = token if token is not None else _token_from_env()
        # Read the module constant at call time, not at import time: a default
        # argument binds once, so a test that points the module at a stub server
        # changed nothing and every request went to the real GitHub.
        self.api = (api or API).rstrip("/")
        self.timeout = timeout
        self.sleep = sleep
        self.calls: List[Tuple[str, str]] = []

    # ── transport ────────────────────────────────────────────────────
    def _request(self, method: str, path: str, *, body: Optional[Dict[str, Any]] = None,
                 accept: str = "application/vnd.github+json") -> Tuple[int, Any, Dict[str, str]]:
        url = path if path.startswith("http") else f"{self.api}{path}"
        headers = {"Accept": accept, "User-Agent": USER_AGENT,
                   "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            # A header, not `?access_token=`: a token in a URL lands in logs and
            # in anything that echoes the request back.
            headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode() if body is not None else None
        if data:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        self.calls.append((method, url))
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                parsed = json.loads(raw) if raw.strip() else None
                return response.status, parsed, dict(response.headers)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                payload = {"message": raw.decode("utf-8", "replace")[:300]}
            return self._explain(exc.code, payload, dict(exc.headers or {}))
        except urllib.error.URLError as exc:
            raise GitHubError(f"nie mogę dojść do {self.api}: {exc.reason}") from exc

    @staticmethod
    def _explain(status: int, payload: Any, headers: Dict[str, str]) -> Tuple[int, Any, Dict[str, str]]:
        """Turn a status into a message that names the *kind* of failure.

        403 is both "rate limited" and "no permission", and they need different
        answers: wait, or ask for access. Reporting both as "forbidden" makes a
        person wait an hour for a permission they do not have.
        """
        message = ""
        if isinstance(payload, dict):
            message = str(payload.get("message") or "")
        remaining = headers.get("X-RateLimit-Remaining")
        if status in (403, 429) and (remaining == "0" or "rate limit" in message.lower()):
            reset = headers.get("X-RateLimit-Reset")
            reset_at = float(reset) if reset and reset.isdigit() else None
            when = time.strftime("%H:%M", time.localtime(reset_at)) if reset_at else "?"
            raise RateLimited(f"limit API wyczerpany — wraca o {when}", reset_at=reset_at)
        if status == 401:
            raise GitHubError("token odrzucony (401) — wygasł albo nie ma właściwego zakresu")
        if status == 404:
            raise GitHubError(
                "404 — albo nie ma takiego zasobu, albo token go nie widzi; "
                "GitHub celowo nie odróżnia tych dwóch"
            )
        if status == 422:
            raise GitHubError(f"nie przyjęte (422): {message or 'niepoprawne dane'}")
        if status >= 400:
            raise GitHubError(f"{status}: {message or 'błąd API'}")
        return status, payload, headers

    def get(self, path: str, **kwargs: Any) -> Any:
        _status, payload, _headers = self._request("GET", path, **kwargs)
        return payload

    def post(self, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        _status, payload, _headers = self._request("POST", path, body=body or {})
        return payload

    def put(self, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        _status, payload, _headers = self._request("PUT", path, body=body or {})
        return payload

    # ── what a person asks for ───────────────────────────────────────
    def whoami(self) -> Dict[str, Any]:
        user = self.get("/user")
        return {"login": user.get("login"), "name": user.get("name"),
                "scopes": self._scopes()}

    def _scopes(self) -> List[str]:
        """The token's scopes, which the API gives in a header, not a body."""
        try:
            _status, _payload, headers = self._request("HEAD", "/user")
        except GitHubError:
            return []
        raw = headers.get("X-OAuth-Scopes") or ""
        return [scope.strip() for scope in raw.split(",") if scope.strip()]

    def pull(self, repo: str, number: int, *, with_checks: bool = True) -> PullRequest:
        data = self.get(f"/repos/{repo}/pulls/{number}")
        pr = PullRequest(
            number=int(data.get("number", number)),
            title=data.get("title", ""),
            state=data.get("state", ""),
            draft=bool(data.get("draft")),
            mergeable=data.get("mergeable"),
            head=(data.get("head") or {}).get("ref", ""),
            base=(data.get("base") or {}).get("ref", ""),
            url=data.get("html_url", ""),
        )
        if with_checks:
            pr.checks = self.checks(repo, number)
        return pr

    def checks(self, repo: str, number: int) -> List[Check]:
        """Check runs plus legacy commit statuses, because repos have both.

        The SHA has to come from the pull request's own head: `HEAD` in a URL
        path is not the PR's commit, and querying it returns checks for whatever
        the default branch points at — which look green and are not this PR.
        """
        found: List[Check] = []
        try:
            data = self.get(f"/repos/{repo}/pulls/{number}")
            sha = ((data or {}).get("head") or {}).get("sha", "")
        except GitHubError:
            sha = ""
        if sha:
            try:
                payload = self.get(f"/repos/{repo}/commits/{sha}/check-runs?per_page=100")
                for run in (payload or {}).get("check_runs", []):
                    found.append(Check(name=run.get("name", ""),
                                       status=run.get("status", ""),
                                       conclusion=run.get("conclusion") or "",
                                       url=run.get("html_url", "")))
            except GitHubError:
                pass
            try:
                payload = self.get(f"/repos/{repo}/commits/{sha}/status")
                for status in (payload or {}).get("statuses", []):
                    found.append(Check(name=status.get("context", ""),
                                       status="completed",
                                       conclusion=status.get("state", ""),
                                       url=status.get("target_url", "")))
                # GitHub reports `state: pending` for "no statuses at all", which
                # is not a wait — it is an empty set. Treating it as pending made
                # a fully green pull request read as "still running" (seen on
                # PR #56, whose three check runs all passed). Only a *non-empty*
                # pending status is a blocker.
                statuses = (payload or {}).get("statuses") or []
                if not statuses and (payload or {}).get("state") == "pending":
                    pass
                elif statuses and (payload or {}).get("state") == "pending":
                    found.append(Check(name="commit status", status="pending"))
            except GitHubError:
                pass
        return found

    def checks_summary(self, pr: PullRequest) -> Dict[str, Any]:
        pending, failed = pr.blocking()
        return {
            "total": len(pr.checks),
            "pending": [c.name for c in pending],
            "failed": [c.name for c in failed],
            "ok": [c.name for c in pr.checks if c.state == "ok"],
        }

    def plan_merge(self, repo: str, number: int) -> Dict[str, Any]:
        """What would happen if a merge were attempted, and why.

        The refusal is the point. A helper that merges whatever it is given,
        given a pull request whose Windows job is still running, merges a build
        nobody has seen pass.
        """
        pr = self.pull(repo, number)
        summary = self.checks_summary(pr)
        blockers: List[str] = []
        if pr.state != "open":
            blockers.append(f"PR jest {pr.state}, nie open")
        if pr.draft:
            blockers.append("PR jest szkicem")
        if pr.mergeable is False:
            blockers.append("jest konflikt z bazą — najpierw rebase")
        if summary["pending"]:
            blockers.append("trwa jeszcze: " + ", ".join(summary["pending"]))
        if summary["failed"]:
            blockers.append("padło: " + ", ".join(summary["failed"]))
        return {
            "repo": repo,
            "number": number,
            "would_merge": not blockers,
            "blockers": blockers,
            "checks": summary,
            "pr": pr.to_dict(),
        }

    def merge(self, repo: str, number: int, *, method: str = "merge",
              wait_for_checks: bool = True) -> Dict[str, Any]:
        """Merge, but only after the plan says it may.

        ``wait_for_checks=False`` exists for a branch that deliberately has no
        checks, and it is a named argument so it reads as the decision it is.
        """
        if method not in ("merge", "squash", "rebase"):
            raise GitHubError(f"metoda {method!r} nie istnieje; są merge, squash, rebase")
        plan = self.plan_merge(repo, number)
        if wait_for_checks and not plan["would_merge"]:
            raise GitHubError("nie merguję: " + "; ".join(plan["blockers"]))
        result = self.put(f"/repos/{repo}/pulls/{number}/merge",
                          {"merge_method": method})
        return {"merged": bool((result or {}).get("merged")),
                "message": (result or {}).get("message", ""),
                "sha": (result or {}).get("sha", ""),
                "checks": plan["checks"]}

    def issues(self, repo: str, *, state: str = "open", limit: int = 20,
               labels: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        """Open issues, without pull requests — the API returns both in one list."""
        query = f"?state={state}&per_page={min(limit * 2, 100)}"
        if labels:
            query += "&labels=" + urllib.parse.quote(",".join(labels))
        items = self.get(f"/repos/{repo}/issues{query}") or []
        found: List[Dict[str, Any]] = []
        for item in items:
            if "pull_request" in item:
                continue  # a PR is not an issue, even though the endpoint says so
            found.append({
                "number": item.get("number"),
                "title": item.get("title", ""),
                "labels": [label.get("name", "") for label in item.get("labels") or []],
                "url": item.get("html_url", ""),
            })
            if len(found) >= limit:
                break
        return found

    def workflows(self, repo: str, *, limit: int = 10) -> List[Dict[str, Any]]:
        """Recent workflow runs: the answer to 'what broke' is usually here."""
        payload = self.get(f"/repos/{repo}/actions/runs?per_page={limit}") or {}
        runs = []
        for run in payload.get("workflow_runs", [])[:limit]:
            runs.append({
                "name": run.get("name", ""),
                "branch": run.get("head_branch", ""),
                "status": run.get("status", ""),
                "conclusion": run.get("conclusion") or "",
                "url": run.get("html_url", ""),
            })
        return runs

    def failed_log(self, repo: str, *, run_id: Optional[int] = None) -> Dict[str, Any]:
        """The failed jobs of a run, by name — which is what a log search needs."""
        if run_id is None:
            payload = self.get(f"/repos/{repo}/actions/runs?per_page=5") or {}
            for run in payload.get("workflow_runs", []):
                if (run.get("conclusion") or "") in FAILED_STATES:
                    run_id = run.get("id")
                    break
        if run_id is None:
            return {"error": "ostatnie uruchomienia nie padły"}
        payload = self.get(f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100") or {}
        failed = []
        for job in payload.get("jobs", []):
            if (job.get("conclusion") or "") in FAILED_STATES:
                failed.append({
                    "job": job.get("name", ""),
                    "steps": [s.get("name") for s in job.get("steps", [])
                              if (s.get("conclusion") or "") in FAILED_STATES],
                })
        return {"run_id": run_id, "failed": failed}


def _token_from_env() -> Optional[str]:
    """Where a token legitimately lives: the environment, or `gh`'s own file.

    Not a command-line argument — that is in `ps` for anyone on the machine.
    """
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(name)
        if value:
            return value.strip()
    try:
        from .github_auth import token_from_gh  # optional helper, added below

        return token_from_gh()
    except Exception:
        return None


def advise(plan: Dict[str, Any]) -> List[str]:
    """What to do about a plan that says no."""
    steps: List[str] = []
    if plan["would_merge"]:
        steps.append("Nic nie blokuje merge'a — plan i stan się zgadzają.")
        return steps
    checks = plan["checks"]
    if checks["pending"]:
        steps.append(
            f"Trwa jeszcze {len(checks['pending'])}: {', '.join(checks['pending'])}. "
            f"Poczekaj — merge przed zielonym to merge build'a, którego nikt nie widział."
        )
    if checks["failed"]:
        steps.append(
            f"Padło {len(checks['failed'])}: {', '.join(checks['failed'])}. "
            f"To nie jest 'spróbujmy jeszcze raz' — najpierw przeczytaj log."
        )
    for blocker in plan["blockers"]:
        if blocker.startswith("PR jest szkicem"):
            steps.append("Szkic trzeba najpierw oznaczyć jako gotowy do przeglądu.")
        if blocker.startswith("jest konflikt"):
            steps.append("Konflikt: rebase na bazę, potem jeszcze raz plan.")
    return steps
