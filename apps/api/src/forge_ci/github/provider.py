"""Authoritative GitHub reads. No webhook-controlled hosts or redirects."""

import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx
import jwt

from .inbox import label, positive, sha
from .settings import Project, SigningApp

API = "https://api.github.com"
logger = logging.getLogger("uvicorn.error")


class SyncFailure(Exception):
    def __init__(self, code: str, delay: int = 0) -> None:
        self.code = code
        self.delay = delay


def app_jwt(cfg: SigningApp) -> str:
    if not cfg.private_key:
        raise SyncFailure("missing_key")
    now = int(time.time())
    return jwt.encode(
        {"iat": now - 60, "exp": now + 480, "iss": str(cfg.app_id)},
        cfg.private_key.read_bytes(),
        algorithm="RS256",
    )


def checked(response: httpx.Response) -> Any:
    headers = response.headers
    if response.status_code == 429 or (
        response.status_code == 403
        and (
            "retry-after" in headers
            or headers.get("x-ratelimit-remaining") == "0"
            # A secondary limit may be named only in the message.
            or "rate limit" in response.text.lower()
        )
    ):
        delay = int(headers.get("retry-after", "60"))
        reset = int(headers.get("x-ratelimit-reset", "0")) - int(time.time())
        raise SyncFailure("rate_limited", max(delay, reset))
    if response.is_redirect or response.status_code in (403, 404, 422):
        logger.warning("GitHub answered %s: %.200r", response.status_code, response.text)
        raise SyncFailure("access_denied")
    return response.raise_for_status().json()


def when(value: Any) -> int | None:
    return int(datetime.fromisoformat(value).timestamp()) if value else None


def pull(raw: dict[str, Any], project: Project) -> dict[str, Any]:
    head, base = raw["head"], raw["base"]
    if positive(base["repo"]["id"]) != project.id or raw["state"] not in ("open", "closed"):
        raise ValueError
    return dict(
        project=project.id,
        number=positive(raw["number"]),
        title=label(raw["title"]),
        author=label(raw["user"]["login"]),
        head_sha=sha(head["sha"]),
        base_sha=sha(base["sha"]),
        ref=label(head["ref"]),
        draft=bool(raw.get("draft")),
        fork=not head.get("repo") or positive(head["repo"]["id"]) != project.id,
        state=raw["state"],
        closed=when(raw.get("closed_at")),
        merged=when(raw.get("merged_at")),
    )


def snapshot(
    http: httpx.Client,
    project: Project,
    auth: str,
    unknown: Callable[[set[int]], list[int]] = lambda seen: [],
) -> tuple[list[dict[str, Any]], SyncFailure | None]:
    """Every open pull request, and those `unknown` asks for because they are not open.

    A rate limit met while asking for the latter is returned, so the rest can still be saved.
    """
    token = checked(
        http.post(
            f"{API}/app/installations/{project.installation}/access_tokens",
            headers={"Authorization": "Bearer " + auth},
            json={"repository_ids": [project.id], "permissions": {"pull_requests": "read"}},
        )
    )
    headers = {"Authorization": "Bearer " + label(token["token"])}
    url = f"{API}/repos/{project.name}"
    repo = checked(http.get(url, headers=headers))
    if positive(repo["id"]) != project.id or repo["full_name"] != project.name:
        raise SyncFailure("access_denied")
    result: list[dict[str, Any]] = []
    for page in range(1, 51):
        response = http.get(
            url + "/pulls", headers=headers, params={"state": "open", "per_page": 100, "page": page}
        )
        data = checked(response)
        if not isinstance(data, list):
            raise ValueError
        result.extend(pull(item, project) for item in data)
        if "next" not in response.links:
            break
    else:
        raise SyncFailure("page_limit")
    for number in unknown({p["number"] for p in result}):
        try:
            raw = checked(http.get(f"{url}/pulls/{number}", headers=headers))
            result.append(pull(raw, project))
        except (SyncFailure, httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            # Only how it ended is missing. The next sync asks again.
            if not isinstance(exc, SyncFailure):
                break
            if exc.code == "rate_limited":
                return result, exc
    return result, None
