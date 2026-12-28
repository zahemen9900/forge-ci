"""GitHub Actions reads and just-in-time runners. Tokens cover a single repository."""

import re
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx

from forge_ci.github.inbox import label, positive, sha
from forge_ci.github.provider import API, SyncFailure, checked
from forge_ci.github.settings import Project

PERMISSIONS = {"actions": "read", "administration": "write"}


def when(value: Any) -> int | None:
    return int(datetime.fromisoformat(value).timestamp()) if value else None


class GitHubActions:
    """One instance per process. Unchanged polls return 304 and cost no rate limit."""

    def __init__(self, http: httpx.Client, signer: Callable[[Project], str]):
        self.http = http
        self.signer = signer
        self.tokens: dict[int, tuple[float, str]] = {}
        self.cache: dict[str, tuple[str, Any]] = {}
        self.polled: dict[int, float] = {}
        self.failures: dict[int, str] = {}

    def token(self, p: Project) -> str:
        expires, token = self.tokens.get(p.id, (0.0, ""))
        if expires < time.time() + 300:
            data = checked(
                self.http.post(
                    f"{API}/app/installations/{p.installation}/access_tokens",
                    headers={"Authorization": "Bearer " + self.signer(p)},
                    json={"repository_ids": [p.id], "permissions": PERMISSIONS},
                )
            )
            token = label(data["token"])
            self.tokens[p.id] = (float(when(data["expires_at"]) or 0), token)
        return token

    def get(self, p: Project, path: str) -> Any:
        url = f"{API}/repos/{p.name}{path}"
        etag, body = self.cache.get(url, ("", None))
        headers = {"Authorization": "Bearer " + self.token(p)}
        if etag:
            headers["If-None-Match"] = etag
        response = self.http.get(url, headers=headers)
        if response.status_code == 304:
            return body
        if response.status_code == 401:
            self.tokens.pop(p.id, None)
        data = checked(response)
        if tag := response.headers.get("etag"):
            if len(self.cache) > 512:
                self.cache.clear()
            self.cache[url] = (tag, data)
        return data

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
