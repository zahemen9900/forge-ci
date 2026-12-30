"""GitHub Actions reads and just-in-time runners. Tokens cover a single repository."""

import re
import time
from collections.abc import Callable
from typing import Any

import httpx

from forge_ci.github.inbox import label, positive, sha
from forge_ci.github.provider import API, SyncFailure, checked
from forge_ci.github.provider import when as when
from forge_ci.github.settings import Project

PERMISSIONS = {"actions": "read", "administration": "write"}
CACHED = 512


def pushed(data: Any) -> tuple[int, dict[int, int]]:
    repos = data["repositories"]
    return len(repos), {positive(r["id"]): when(r["pushed_at"]) or 0 for r in repos}


class GitHubActions:
    """One instance per process. Unchanged polls return 304 and cost no rate limit."""

    def __init__(self, http: httpx.Client, signer: Callable[[Project], str]):
        self.http = http
        self.signer = signer
        self.tokens: dict[str, tuple[float, str]] = {}
        self.cache: dict[str, tuple[str, Any]] = {}
        self.polled: dict[int, float] = {}
        self.failures: dict[int, str] = {}
        # When to list an installation again, after it failed.
        self.paused: dict[int, float] = {}
        # Whether GitHub limited a repository read in the latest cycle.
        self.limited = False

    def token(self, p: Project) -> str:
        scope = {"repository_ids": [p.id], "permissions": PERMISSIONS}
        return self.issue(p, f"repository {p.id}", scope)

    def issue(self, p: Project, key: str, scope: dict[str, Any]) -> str:
        expires, token = self.tokens.get(key, (0.0, ""))
        if expires < time.time() + 300:
            data = checked(
                self.http.post(
                    f"{API}/app/installations/{p.installation}/access_tokens",
                    headers={"Authorization": "Bearer " + self.signer(p)},
                    json=scope,
                )
            )
            token = label(data["token"])
            self.tokens[key] = (float(when(data["expires_at"]) or 0), token)
        return token

    def get(self, p: Project, path: str) -> Any:
        return self.read(f"repository {p.id}", self.token(p), f"/repos/{p.name}{path}")

    def read(
        self, key: str, token: str, path: str, keep: Callable[[Any], Any] = lambda data: data
    ) -> Any:
        """Return what `keep` takes from the answer, from memory if GitHub has no change."""
        # Two accounts can get different answers from one address.
        entry = key + " " + path
        etag, body = self.cache.get(entry, ("", None))
        headers = {"Authorization": "Bearer " + token}
        if etag:
            headers["If-None-Match"] = etag
        response = self.http.get(API + path, headers=headers)
        if response.status_code == 304:
            self.remember(entry, etag, body)
            return body
        if response.status_code == 401:
            self.tokens.pop(key, None)
        data = keep(checked(response))
        if tag := response.headers.get("etag"):
            self.remember(entry, tag, data)
        return data

    def remember(self, entry: str, etag: str, data: Any) -> None:
        """Drop the answers unused for longest, so repositories read often stay cached."""
        self.cache.pop(entry, None)
        self.cache[entry] = (etag, data)
        while len(self.cache) > CACHED:
            del self.cache[next(iter(self.cache))]

    def pushes(self, p: Project) -> dict[int, int]:
        """When each repository in this project's installation last received a push.

        This token covers every selected repository, but can read only names and dates.
        """
        key = f"installation {p.installation}"
        found: dict[int, int] = {}
        for page in range(1, 51):
            token = self.issue(p, key, {"permissions": {"metadata": "read"}})
            path = f"/installation/repositories?per_page=100&page={page}"
            count, times = self.read(key, token, path, pushed)
            found |= times
            if count < 100:
                break
        return found

    def private(self, p: Project) -> bool:
        repo = self.get(p, "")
        if positive(repo["id"]) != p.id or repo["full_name"] != p.name:
            raise SyncFailure("access_denied")
        if p.account and positive(repo["owner"]["id"]) != p.account:
            raise SyncFailure("access_denied")
        return repo["private"] is True

    def open_jobs(self, p: Project) -> list[dict[str, Any]]:
        found: dict[int, dict[str, Any]] = {}
        # A running workflow can still contain queued jobs.
        for status in ("queued", "in_progress"):
            data = self.get(p, f"/actions/runs?status={status}&per_page=50")
            for run in data["workflow_runs"]:
                head = run.get("head_repository") or {}
                trusted = head.get("id") == p.id
                jobs = self.get(p, f"/actions/runs/{positive(run['id'])}/jobs?per_page=100")
                for raw in jobs["jobs"]:
                    found[positive(raw["id"])] = self.job(p, raw, run, trusted)
        return list(found.values())

    def job(
        self,
        p: Project,
        raw: dict[str, Any],
        run: dict[str, Any] | None = None,
        trusted: bool = True,
    ) -> dict[str, Any]:
        run = run or {}
        # GitHub leaves this empty for forks, and again once the pull request is closed.
        pulls = [q for q in run.get("pull_requests") or [] if q["base"]["repo"]["id"] == p.id]
        url = str(raw.get("html_url") or "")
        if not url.startswith(f"https://github.com/{p.name}/"):
            url = f"https://github.com/{p.name}/actions"
        return dict(
            id=positive(raw["id"]),
            project=p.id,
            run_id=positive(raw["run_id"]),
            workflow=label(raw.get("workflow_name") or "Workflow"),
            name=label(raw["name"]),
            branch=str(raw.get("head_branch") or "")[:255],
            sha=sha(raw["head_sha"]),
            event=str(run.get("event") or "")[:64],
            pull=positive(pulls[0]["number"]) if pulls else None,
            url=url,
            status=str(raw["status"])[:32],
            conclusion=raw.get("conclusion"),
            labels=[str(name).lower() for name in raw["labels"]],
            trusted=trusted,
            runner=raw.get("runner_name") or None,
            created=when(raw["created_at"]) or 0,
            started=when(raw.get("started_at")),
            completed=when(raw.get("completed_at")),
        )

    def one_job(self, p: Project, job: int) -> dict[str, Any]:
        return self.job(p, self.get(p, f"/actions/jobs/{job}"))

    def create_runner(self, p: Project, name: str, labels: list[str]) -> tuple[int, str]:
        data = checked(
            self.http.post(
                f"{API}/repos/{p.name}/actions/runners/generate-jitconfig",
                headers={"Authorization": "Bearer " + self.token(p)},
                json=dict(name=name, runner_group_id=1, labels=labels, work_folder="_work"),
            )
        )
        config = data["encoded_jit_config"]
        if not isinstance(config, str) or not re.fullmatch("[A-Za-z0-9+/=_-]+", config):
            raise ValueError
        return positive(data["runner"]["id"]), config

    def busy(self, p: Project, runner: int) -> bool:
        response = self.http.get(
            f"{API}/repos/{p.name}/actions/runners/{runner}",
            headers={"Authorization": "Bearer " + self.token(p)},
        )
        return response.status_code != 404 and bool(checked(response)["busy"])

    def delete_runner(self, p: Project, runner: int) -> None:
        response = self.http.delete(
            f"{API}/repos/{p.name}/actions/runners/{runner}",
            headers={"Authorization": "Bearer " + self.token(p)},
        )
        # A finished one-use runner has already been removed by GitHub.
        if response.status_code not in (204, 404):
            checked(response)

    def logs(self, p: Project, job: int, step: int | None = None) -> tuple[str, bool]:
        """Read one short-lived download without forwarding App credentials."""
        suffix = f"/steps/{step}" if step is not None else ""
        url = f"{API}/repos/{p.name}/actions/jobs/{job}{suffix}/logs"
        response = self.http.get(
            url, headers={"Authorization": "Bearer " + self.token(p)}, follow_redirects=False
        )
        if response.status_code != 302:
            raise SyncFailure("unavailable")
        target = httpx.URL(response.headers["location"])
        if (
            target.scheme != "https"
            or target.userinfo
            or target.port is not None
            or not target.host.endswith(
                (
                    ".blob.core.windows.net",
                    ".actions.githubusercontent.com",
                    ".githubusercontent.com",
                )
            )
        ):
            raise SyncFailure("unexpected_download")
        # A standalone request avoids the original Authorization and all client cookies.
        request = httpx.Request("GET", target, headers={"Accept-Encoding": "identity"})
        download = self.http.send(request, auth=None, stream=True, follow_redirects=False)
        limit = 512 * 1024
        try:
            if (
                download.status_code != 200
                or download.headers.get("content-encoding", "identity") != "identity"
            ):
                raise SyncFailure("unavailable")
            raw = bytearray()
            for chunk in download.iter_bytes(16384):
                raw.extend(chunk)
                if len(raw) > limit:
                    break
            truncated = len(raw) > limit
            if truncated:
                raw = raw[:limit].rpartition(b"\n")[0]
            return raw.decode("utf-8-sig", errors="replace"), truncated
        finally:
            download.close()
