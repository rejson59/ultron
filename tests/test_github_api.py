"""The GitHub client is judged by what it refuses to do.

Merging is one HTTP call; the value is in the four checks before it. These tests
run against a stub API over a real socket, so the header, the status code and
the body are what actually go over the wire — not what a mock agreed to.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ultron import github_api


# ── a stub GitHub ─────────────────────────────────────────────────────
class Stub:
    def __init__(self):
        self.requests = []
        self.routes = {}
        self.headers_seen = []

    def on(self, path, payload, status=200, headers=None):
        self.routes[path] = (status, payload, headers or {})


@pytest.fixture()
def github():
    stub = Stub()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def _answer(self, method):
            stub.requests.append((method, self.path))
            stub.headers_seen.append(dict(self.headers))
            entry = stub.routes.get(self.path)
            if entry is None:
                body = json.dumps({"message": "Not Found"}).encode()
                self.send_response(404)
            else:
                status, payload, extra = entry
                body = json.dumps(payload).encode()
                self.send_response(status)
                for key, value in extra.items():
                    self.send_header(key, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(body)

        def do_GET(self):
            self._answer("GET")

        def do_POST(self):
            self._answer("POST")

        def do_PUT(self):
            self._answer("PUT")

        def do_HEAD(self):
            self._answer("HEAD")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield stub, github_api.Client("tok", api=f"http://127.0.0.1:{server.server_address[1]}")
    server.shutdown()
    server.server_close()


PR_OPEN = {"number": 7, "title": "Fix the thing", "state": "open", "draft": False,
           "mergeable": True, "head": {"ref": "fix", "sha": "abc123"}, "base": {"ref": "main"},
           "html_url": "https://github.com/o/r/pull/7"}


def with_checks(stub, runs, statuses=None):
    stub.on("/repos/o/r/pulls/7", PR_OPEN)
    stub.on("/repos/o/r/commits/abc123/check-runs?per_page=100", {"check_runs": runs})
    stub.on("/repos/o/r/commits/abc123/status", {"statuses": statuses or [], "state": "success"})


# ── the token ─────────────────────────────────────────────────────────
def test_the_token_travels_in_a_header_not_the_url(github):
    stub, client = github
    stub.on("/user", {"login": "marek", "name": "Marek"})
    client.whoami()
    assert "Authorization" in stub.headers_seen[0]
    assert stub.headers_seen[0]["Authorization"] == "Bearer tok"
    assert "tok" not in stub.requests[0][1], "a token in a URL is in every log on the way"


def test_no_token_means_no_authorization_header(github):
    stub, client = github
    client.token = None
    stub.on("/user", {"login": "x"})
    client.whoami()
    assert "Authorization" not in stub.headers_seen[0]


def test_scopes_come_from_the_header_github_puts_them_in(github):
    stub, client = github
    stub.on("/user", {"login": "x"}, headers={"X-OAuth-Scopes": "repo, workflow"})
    assert client.whoami()["scopes"] == ["repo", "workflow"]


# ── the refusal that is the reason this exists ────────────────────────
def test_a_pending_check_blocks_the_merge(github):
    stub, client = github
    with_checks(stub, [{"name": "test (windows)", "status": "in_progress", "conclusion": None}])
    plan = client.plan_merge("o/r", 7)
    assert plan["would_merge"] is False
    assert "test (windows)" in " ".join(plan["blockers"])


def test_merging_a_pr_with_a_pending_check_raises_and_does_not_call_merge(github):
    """The whole point: a helper that merges whatever it is given will one day
    merge a build nobody has seen pass."""
    stub, client = github
    with_checks(stub, [{"name": "test (windows)", "status": "queued", "conclusion": None}])
    with pytest.raises(github_api.GitHubError) as caught:
        client.merge("o/r", 7)
    assert "trwa jeszcze" in str(caught.value)
    assert not any(method == "PUT" for method, _path in stub.requests)


def test_a_failed_check_blocks_and_says_which(github):
    stub, client = github
    with_checks(stub, [{"name": "lint", "status": "completed", "conclusion": "failure"}])
    plan = client.plan_merge("o/r", 7)
    assert plan["would_merge"] is False
    assert plan["checks"]["failed"] == ["lint"]


def test_a_draft_is_not_mergeable(github):
    stub, client = github
    stub.on("/repos/o/r/pulls/7", dict(PR_OPEN, draft=True))
    stub.on("/repos/o/r/commits/abc123/check-runs?per_page=100", {"check_runs": []})
    stub.on("/repos/o/r/commits/abc123/status", {"statuses": [], "state": "success"})
    assert client.plan_merge("o/r", 7)["would_merge"] is False


def test_a_conflict_is_not_mergeable(github):
    stub, client = github
    stub.on("/repos/o/r/pulls/7", dict(PR_OPEN, mergeable=False))
    stub.on("/repos/o/r/commits/abc123/check-runs?per_page=100", {"check_runs": []})
    stub.on("/repos/o/r/commits/abc123/status", {"statuses": [], "state": "success"})
    plan = client.plan_merge("o/r", 7)
    assert any("konflikt" in b for b in plan["blockers"])


def test_all_green_merges_and_says_what_it_saw(github):
    stub, client = github
    with_checks(stub, [
        {"name": "linux", "status": "completed", "conclusion": "success"},
        {"name": "macos", "status": "completed", "conclusion": "success"},
    ])
    stub.on("/repos/o/r/pulls/7/merge", {"merged": True, "sha": "def456"})
    result = client.merge("o/r", 7)
    assert result["merged"] is True
    assert result["checks"]["total"] == 2


def test_skipped_is_not_pending(github):
    """A skipped job is a decision by the repository, not a wait. Blocking on it
    would make some pull requests unmergeable forever."""
    stub, client = github
    with_checks(stub, [{"name": "gui", "status": "completed", "conclusion": "skipped"}])
    assert client.plan_merge("o/r", 7)["would_merge"] is True


# ── error kinds that need different answers ───────────────────────────
def test_a_rate_limit_is_reported_as_a_rate_limit_with_a_reset_time(github):
    stub, client = github
    stub.on("/user", {"message": "API rate limit exceeded"}, status=403,
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1767225600"})
    with pytest.raises(github_api.RateLimited) as caught:
        client.whoami()
    assert caught.value.reset_at == 1767225600


def test_a_missing_permission_is_not_reported_as_a_rate_limit(github):
    """Both are 403. Telling a person to wait an hour for a permission they do
    not have is worse than telling them nothing."""
    stub, client = github
    stub.on("/user", {"message": "Resource not accessible by integration"}, status=403,
            headers={"X-RateLimit-Remaining": "4999"})
    with pytest.raises(github_api.GitHubError) as caught:
        client.whoami()
    assert not isinstance(caught.value, github_api.RateLimited)


def test_a_404_says_github_deliberately_hides_which_reason(github):
    stub, client = github
    with pytest.raises(github_api.GitHubError) as caught:
        client.get("/repos/o/private")
    assert "404" in str(caught.value) and "nie widzi" in str(caught.value)


def test_a_bad_merge_method_is_refused_before_any_request(github):
    stub, client = github
    with pytest.raises(github_api.GitHubError):
        client.merge("o/r", 7, method="force")
    assert stub.requests == []


# ── issues and runs ───────────────────────────────────────────────────
def test_pull_requests_are_not_listed_as_issues(github):
    """The issues endpoint returns both. Counting PRs as issues is how a
    backlog number becomes wrong."""
    stub, client = github
    stub.on("/repos/o/r/issues?state=open&per_page=40", [
        {"number": 1, "title": "a real issue", "labels": []},
        {"number": 2, "title": "a pull request", "pull_request": {}, "labels": []},
    ])
    found = client.issues("o/r")
    assert [item["number"] for item in found] == [1]


def test_failures_are_located_by_run_and_step(github):
    stub, client = github
    stub.on("/repos/o/r/actions/runs?per_page=5", {"workflow_runs": [
        {"id": 99, "conclusion": "failure", "name": "tests"}]})
    stub.on("/repos/o/r/actions/runs/99/jobs?per_page=100", {"jobs": [
        {"name": "test (windows)", "conclusion": "failure",
         "steps": [{"name": "Test", "conclusion": "failure"},
                   {"name": "Checkout", "conclusion": "success"}]}]})
    result = client.failed_log("o/r")
    assert result["run_id"] == 99
    assert result["failed"] == [{"job": "test (windows)", "steps": ["Test"]}]


# ── advice ────────────────────────────────────────────────────────────
def test_the_advice_does_not_call_a_failure_a_retry(github):
    stub, client = github
    with_checks(stub, [{"name": "lint", "status": "completed", "conclusion": "failure"}])
    advice = " ".join(github_api.advise(client.plan_merge("o/r", 7)))
    assert "przeczytaj log" in advice
    # The advice names a retry only to say it is not one.
    assert "nie jest 'spróbujmy jeszcze raz'" in advice.lower()


def test_the_advice_on_a_clean_plan_says_so_plainly(github):
    stub, client = github
    with_checks(stub, [{"name": "linux", "status": "completed", "conclusion": "success"}])
    assert "Nic nie blokuje" in github_api.advise(client.plan_merge("o/r", 7))[0]


# ── the CLI ───────────────────────────────────────────────────────────
def test_the_cli_reports_a_plan_and_exits_nonzero_when_blocked(github, monkeypatch, capsys):
    stub, _client = github
    with_checks(stub, [{"name": "test (windows)", "status": "in_progress", "conclusion": None}])
    from ultron.cli import main

    base = _client.api
    monkeypatch.setattr(github_api, "API", base)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    # 1 = the plan says no. That is the exit code a CI step should see.
    assert main(["gh", "o/r", "7"]) == 1
    out = capsys.readouterr().out
    assert "test (windows)" in out
    assert "NIE MERGUJ" in out, "the verdict is the thing a person reads first"


def test_an_empty_combined_status_is_not_a_wait(github):
    """GitHub says `pending` when there are no statuses at all. Treating that as
    a wait made a fully green pull request read as "still running" — seen on a
    real PR whose three check runs had all passed."""
    stub, client = github
    stub.on("/repos/o/r/pulls/7", PR_OPEN)
    stub.on("/repos/o/r/commits/abc123/check-runs?per_page=100", {"check_runs": [
        {"name": "linux", "status": "completed", "conclusion": "success"}]})
    stub.on("/repos/o/r/commits/abc123/status", {"statuses": [], "state": "pending"})
    plan = client.plan_merge("o/r", 7)
    assert plan["checks"]["pending"] == []
    assert plan["would_merge"] is True


def test_a_non_empty_pending_commit_status_does_block(github):
    """A legacy status that is actually running is a real wait."""
    stub, client = github
    stub.on("/repos/o/r/pulls/7", PR_OPEN)
    stub.on("/repos/o/r/commits/abc123/check-runs?per_page=100", {"check_runs": []})
    stub.on("/repos/o/r/commits/abc123/status", {"statuses": [
        {"context": "ci/legacy", "state": "pending"}], "state": "pending"})
    plan = client.plan_merge("o/r", 7)
    assert "ci/legacy" in " ".join(plan["checks"]["pending"])
