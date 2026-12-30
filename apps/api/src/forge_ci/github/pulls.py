"""Authoritative, ETag-cached pull request detail reads scoped to pull_requests: read."""

import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
from forge_contracts.github import (
    PullComment,
    PullCommit,
    PullFile,
    PullLabel,
    PullReview,
    PullReviewComment,
)

from .inbox import label, positive, sha
from .provider import API, SyncFailure, checked, when
from .settings import Project

PERMISSIONS = {"pull_requests": "read"}
CACHED = 512
DETAIL_CACHED = 256
OPEN_TTL = 30.0
CLOSED_TTL = 300.0
MAX_PAGES = 3
MAX_REVIEW_PAGES = 2
MAX_PATCH_CHARS = 200_000
HEX_COLOR = re.compile(r"^[0-9a-fA-F]{6}$")


def safe_url(p: Project, raw: Any, fallback: str) -> str:
    value = str(raw or "")
    prefix = f"https://github.com/{p.name}/"
    return value if value.startswith(prefix) else fallback


def safe_login(user: Any) -> str:
    if isinstance(user, dict):
        login = user.get("login")
        if isinstance(login, str) and 0 < len(login) <= 255:
            return login
    return "ghost"


def safe_color(raw: Any) -> str:
    if isinstance(raw, str) and HEX_COLOR.fullmatch(raw):
        return raw.lower()
    return "646661"


def safe_int(raw: Any) -> int:
    return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else 0


def safe_optional_int(raw: Any) -> int | None:
    return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else None


def safe_text(raw: Any) -> str:
    return raw if isinstance(raw, str) else ""


def trim_patch(raw: Any) -> tuple[str | None, bool]:
    if not isinstance(raw, str):
        return None, False
    if len(raw) <= MAX_PATCH_CHARS:
        return raw, False
    cut = raw[:MAX_PATCH_CHARS].rpartition("\n")[0] or raw[:MAX_PATCH_CHARS]
    return cut, True


def checked_detail(response: httpx.Response) -> Any:
    if response.status_code == 404:
        raise SyncFailure("not_found")
    return checked(response)


class GitHubPulls:
    """Thread-safe, ETag-cached reader for pull request details, diffs, commits, and comments."""

    def __init__(self, http: httpx.Client, signer: Callable[[Project], str]):
        self.http = http
        self.signer = signer
        self._lock = threading.Lock()
        self.tokens: dict[str, tuple[float, str]] = {}
        self.cache: dict[str, tuple[str, Any, bool]] = {}
        self.detail_cache: dict[tuple[int, int, str, int], tuple[float, dict[str, Any]]] = {}

    def token(self, p: Project) -> str:
        key = f"pr:{p.id}:{p.installation}"
        with self._lock:
            expires, cached = self.tokens.get(key, (0.0, ""))
            if expires >= time.time() + 300 and cached:
                return cached
        data = checked(
            self.http.post(
                f"{API}/app/installations/{p.installation}/access_tokens",
                headers={"Authorization": "Bearer " + self.signer(p)},
                json={"repository_ids": [p.id], "permissions": PERMISSIONS},
            )
        )
        issued = label(data["token"])
        exp = float(when(data.get("expires_at")) or (time.time() + 3600))
        with self._lock:
            self.tokens[key] = (exp, issued)
        return issued

    def read(self, p: Project, path: str) -> tuple[Any, bool]:
        key = f"pr:{p.id}:{p.installation}"
        entry = f"{key} /repos/{p.name}{path}"
        with self._lock:
            etag, body, has_next = self.cache.get(entry, ("", None, False))
        headers = {
            "Authorization": "Bearer " + self.token(p),
            "Accept": "application/vnd.github+json",
        }
        if etag:
            headers["If-None-Match"] = etag
        response = self.http.get(f"{API}/repos/{p.name}{path}", headers=headers)
        if response.status_code == 304:
            self._remember(entry, etag, body, has_next)
            return body, has_next
        if response.status_code == 401:
            with self._lock:
                self.tokens.pop(key, None)
        data = checked_detail(response)
        more = "next" in response.links
        if tag := response.headers.get("etag"):
            self._remember(entry, tag, data, more)
        return data, more

    def _remember(self, entry: str, etag: str, data: Any, has_next: bool) -> None:
        with self._lock:
            self.cache.pop(entry, None)
            self.cache[entry] = (etag, data, has_next)
            while len(self.cache) > CACHED:
                del self.cache[next(iter(self.cache))]

    def paginate(self, p: Project, path: str, max_pages: int = MAX_PAGES) -> tuple[list[Any], bool]:
        items: list[Any] = []
        truncated = False
        sep = "&" if "?" in path else "?"
        for page in range(1, max_pages + 1):
            data, has_next = self.read(p, f"{path}{sep}per_page=100&page={page}")
            if not isinstance(data, list):
                raise ValueError("Expected list response from GitHub")
            items.extend(data)
            if not has_next:
                break
            if page == max_pages:
                truncated = True
        return items, truncated

    def _remember_detail(
        self, key: tuple[int, int, str, int], ttl: float, data: dict[str, Any]
    ) -> None:
        with self._lock:
            self.detail_cache.pop(key, None)
            self.detail_cache[key] = (time.monotonic() + ttl, data)
            while len(self.detail_cache) > DETAIL_CACHED:
                del self.detail_cache[next(iter(self.detail_cache))]

    def _issue_comments(self, p: Project, number: int) -> tuple[list[Any], bool]:
        try:
            return self.paginate(p, f"/issues/{number}/comments", MAX_PAGES)
        except SyncFailure as exc:
            if exc.code in ("access_denied", "not_found"):
                return [], False
            raise

    def detail(self, p: Project, number: int, *, refresh: bool = False) -> dict[str, Any]:
        cache_key = (p.id, p.installation, p.name, number)
        if not refresh:
            with self._lock:
                cached = self.detail_cache.get(cache_key)
                if cached is not None:
                    expires, payload = cached
                    if expires > time.monotonic():
                        self.detail_cache.pop(cache_key, None)
                        self.detail_cache[cache_key] = cached
                        return dict(payload)
                    self.detail_cache.pop(cache_key, None)

        raw, _ = self.read(p, f"/pulls/{number}")
        if not isinstance(raw, dict):
            raise ValueError("Expected pull request object")
        head, base = raw["head"], raw["base"]
        if (
            positive(base["repo"]["id"]) != p.id
            or positive(raw["number"]) != number
            or raw["state"] not in ("open", "closed")
        ):
            raise ValueError("Pull request does not belong to this repository")

        pr_url = safe_url(p, raw.get("html_url"), f"https://github.com/{p.name}/pull/{number}")

        with ThreadPoolExecutor(max_workers=5) as pool:
            f_commits = pool.submit(self.paginate, p, f"/pulls/{number}/commits", MAX_PAGES)
            f_files = pool.submit(self.paginate, p, f"/pulls/{number}/files", MAX_PAGES)
            f_reviews = pool.submit(self.paginate, p, f"/pulls/{number}/reviews", MAX_REVIEW_PAGES)
            f_review_comments = pool.submit(
                self.paginate, p, f"/pulls/{number}/comments", MAX_PAGES
            )
            f_comments = pool.submit(self._issue_comments, p, number)
            raw_commits, commits_truncated = f_commits.result()
            raw_files, files_truncated = f_files.result()
            raw_reviews, _ = f_reviews.result()
            raw_review_comments, review_comments_truncated = f_review_comments.result()
            raw_comments, comments_truncated = f_comments.result()

        commits: list[PullCommit] = []
        for item in raw_commits:
            if not isinstance(item, dict):
                continue
            commit_info = item.get("commit") or {}
            author_info = commit_info.get("author") or {}
            committer_info = commit_info.get("committer") or {}
            commit_sha = item.get("sha")
            if not isinstance(commit_sha, str) or len(commit_sha) != 40:
                continue
            author_login = (
                safe_login(item.get("author"))
                if item.get("author")
                else safe_text(author_info.get("name")) or "unknown"
            )
            commits.append(
                PullCommit(
                    sha=commit_sha,
                    message=safe_text(commit_info.get("message")),
                    author=author_login,
                    author_name=safe_text(author_info.get("name")) or None,
                    authored=when(author_info.get("date") or committer_info.get("date")),
                    url=safe_url(
                        p, item.get("html_url"), f"https://github.com/{p.name}/commit/{commit_sha}"
                    ),
                )
            )

        files: list[PullFile] = []
        for item in raw_files:
            if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
                continue
            patch, patch_truncated = trim_patch(item.get("patch"))
            prev = item.get("previous_filename")
            blob = item.get("blob_url")
            files.append(
                PullFile(
                    filename=item["filename"],
                    previous_filename=prev if isinstance(prev, str) else None,
                    status=safe_text(item.get("status")) or "modified",
                    additions=safe_int(item.get("additions")),
                    deletions=safe_int(item.get("deletions")),
                    changes=safe_int(item.get("changes")),
                    patch=patch,
                    patch_truncated=patch_truncated,
                    url=safe_url(p, blob, pr_url) if blob else None,
                )
            )

        comments: list[PullComment] = []
        for item in raw_comments:
            if not isinstance(item, dict):
                continue
            cid = safe_optional_int(item.get("id"))
            created = when(item.get("created_at"))
            if cid is None or created is None:
                continue
            assoc = item.get("author_association")
            comments.append(
                PullComment(
                    id=cid,
                    author=safe_login(item.get("user")),
                    author_association=(
                        assoc if isinstance(assoc, str) and assoc != "NONE" else None
                    ),
                    body=safe_text(item.get("body")),
                    created=created,
                    updated=when(item.get("updated_at")),
                    url=safe_url(p, item.get("html_url"), pr_url),
                )
            )

        reviews: list[PullReview] = []
        for item in raw_reviews:
            if not isinstance(item, dict):
                continue
            rid = safe_optional_int(item.get("id"))
            rstate = safe_text(item.get("state"))
            if rid is None or not rstate or rstate == "PENDING":
                continue
            commit_id = item.get("commit_id")
            reviews.append(
                PullReview(
                    id=rid,
                    author=safe_login(item.get("user")),
                    state=rstate,
                    body=safe_text(item.get("body")),
                    submitted=when(item.get("submitted_at")),
                    commit_sha=commit_id if isinstance(commit_id, str) else None,
                    url=safe_url(p, item.get("html_url"), pr_url),
                )
            )

        review_comments: list[PullReviewComment] = []
        for item in raw_review_comments:
            if not isinstance(item, dict):
                continue
            rcid = safe_optional_int(item.get("id"))
            created = when(item.get("created_at"))
            path = item.get("path")
            if rcid is None or created is None or not isinstance(path, str):
                continue
            line = safe_optional_int(item.get("line"))
            original_line = safe_optional_int(item.get("original_line"))
            start_line = safe_optional_int(
                item.get("start_line") or item.get("original_start_line")
            )
            side = item.get("side")
            commit_id = item.get("commit_id")
            review_comments.append(
                PullReviewComment(
                    id=rcid,
                    in_reply_to=safe_optional_int(item.get("in_reply_to_id")),
                    review_id=safe_optional_int(item.get("pull_request_review_id")),
                    author=safe_login(item.get("user")),
                    body=safe_text(item.get("body")),
                    path=path,
                    line=line,
                    original_line=original_line,
                    start_line=start_line,
                    side=side if side in ("LEFT", "RIGHT") else "RIGHT",
                    diff_hunk=safe_text(item.get("diff_hunk")),
                    commit_sha=commit_id if isinstance(commit_id, str) else None,
                    created=created,
                    updated=when(item.get("updated_at")),
                    outdated=line is None and original_line is not None,
                    url=safe_url(p, item.get("html_url"), pr_url),
                )
            )

        labels = [
            PullLabel(name=item["name"], color=safe_color(item.get("color")))
            for item in (raw.get("labels") or [])
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]
        assignees = [safe_login(u) for u in (raw.get("assignees") or []) if isinstance(u, dict)]
        reviewers = [
            safe_login(u) for u in (raw.get("requested_reviewers") or []) if isinstance(u, dict)
        ]
        merged_by = safe_login(raw["merged_by"]) if isinstance(raw.get("merged_by"), dict) else None
        mergeable_state = raw.get("mergeable_state")

        result = dict(
            number=number,
            title=label(raw["title"]),
            body=safe_text(raw.get("body")),
            author=safe_login(raw.get("user")),
            state=raw["state"],
            draft=bool(raw.get("draft")),
            head_sha=sha(head["sha"]),
            base_sha=sha(base["sha"]),
            ref=label(head["ref"]),
            base_ref=safe_text(base.get("ref")),
            fork=not head.get("repo") or positive(head["repo"]["id"]) != p.id,
            created=when(raw.get("created_at")),
            updated=when(raw.get("updated_at")),
            closed=when(raw.get("closed_at")),
            merged=when(raw.get("merged_at")),
            merged_by=merged_by,
            mergeable_state=mergeable_state if isinstance(mergeable_state, str) else None,
            labels=labels,
            assignees=assignees,
            requested_reviewers=reviewers,
            additions=safe_int(raw.get("additions")),
            deletions=safe_int(raw.get("deletions")),
            changed_files=safe_int(raw.get("changed_files")) or len(files),
            commits_count=safe_int(raw.get("commits")) or len(commits),
            url=pr_url,
            commits=commits,
            commits_truncated=commits_truncated,
            files=files,
            files_truncated=files_truncated,
            comments=comments,
            comments_truncated=comments_truncated,
            reviews=reviews,
            review_comments=review_comments,
            review_comments_truncated=review_comments_truncated,
            github_available=True,
            github_error=None,
        )
        ttl = CLOSED_TTL if raw["state"] == "closed" else OPEN_TTL
        self._remember_detail(cache_key, ttl, result)
        return dict(result)
