import json

import httpx
from forge_ci.github.pulls import MAX_PATCH_CHARS, PERMISSIONS, GitHubPulls
from sqlalchemy import text
from test_github import PR, PROJECT, REPO, SHA, login, reconcile, send
from test_github import client as client  # noqa: F401


def full_pr_payload(number: int = 7, **overrides):
    return (
        dict(
            PR,
            number=number,
            body="## Summary\n- [x] Add detail endpoint\n- [ ] Ship UI",
            created_at="2026-12-28T09:00:00Z",
            updated_at="2026-12-28T10:30:00Z",
            closed_at=None,
            merged_at=None,
            merged_by=None,
            mergeable_state="clean",
            html_url=f"https://github.com/acme/one/pull/{number}",
            labels=[
                {"name": "enhancement", "color": "a2eeef"},
                {"name": "bad-color", "color": "not-hex"},
            ],
            assignees=[{"login": "alice"}],
            requested_reviewers=[{"login": "bob"}],
            additions=12,
            deletions=3,
            changed_files=2,
            commits=2,
        )
        | overrides
    )


def make_transport(
    pr_payload=None,
    commits=None,
    files=None,
    comments=None,
    reviews=None,
    review_comments=None,
    *,
    pr_status: int = 200,
    issue_comments_status: int = 200,
    etag_mode: bool = False,
    paginate_files: int = 1,
    seen: list[tuple[str, str, str | None]] | None = None,
):
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.github.com"
        if seen is not None:
            seen.append((req.method, req.url.path, req.headers.get("if-none-match")))
        if req.method == "POST" and req.url.path == "/app/installations/1/access_tokens":
            body = json.loads(req.content)
            assert body == {"repository_ids": [11], "permissions": PERMISSIONS}
            return httpx.Response(
                201, json={"token": "pr-token", "expires_at": "2036-01-01T00:00:00Z"}
            )
        assert req.headers["authorization"] == "Bearer pr-token"
        path = req.url.path.removeprefix("/repos/acme/one")
        tag = f'W/"{path}:{req.url.params.get("page", "1")}"'
        if etag_mode and req.headers.get("if-none-match") == tag:
            return httpx.Response(304)
        headers = {"ETag": tag} if etag_mode else {}

        if path == "/pulls/7" or path == "/pulls/99":
            if pr_status != 200:
                return httpx.Response(pr_status)
            return httpx.Response(
                200,
                json=pr_payload if pr_payload is not None else full_pr_payload(),
                headers=headers,
            )
        if path.endswith("/commits"):
            return httpx.Response(200, json=commits or [], headers=headers)
        if path.endswith("/files"):
            page = int(req.url.params.get("page", "1"))
            if paginate_files > 1 and page < paginate_files:
                next_url = f"https://api.github.com/repos/acme/one{path}?page={page + 1}"
                headers = {**headers, "Link": f'<{next_url}>; rel="next"'}
            return httpx.Response(200, json=files or [], headers=headers)
        if path.endswith("/reviews"):
            return httpx.Response(200, json=reviews or [], headers=headers)
        if path.endswith("/pulls/7/comments") or path.endswith("/pulls/99/comments"):
            return httpx.Response(200, json=review_comments or [], headers=headers)
        if path.endswith("/issues/7/comments") or path.endswith("/issues/99/comments"):
            if issue_comments_status != 200:
                return httpx.Response(issue_comments_status)
            return httpx.Response(200, json=comments or [], headers=headers)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_pull_detail_full_live_and_local_merge(client):
    send(client)
    reconcile(client)
    with client.app.state.engine.begin() as db:
        db.execute(
            text("""INSERT INTO runners(id,worker,project,status,deadline,expires,started)
            VALUES('runabc','vps-2',11,'running',9999999999,9999999999,1798450000)""")
        )
        db.execute(
            text("""INSERT INTO actions_jobs(id,project,run_id,workflow,name,branch,sha,event,url,
            status,conclusion,runnable,runner,created,started,completed,seen,pull)
            VALUES(501,11,900,'CI','Test API','topic',:sha,'pull_request',
            'https://github.com/acme/one/actions/runs/900/job/501','completed','success',1,
            'forge-runabc',1798450000,1798450005,1798450095,1798450096,7)"""),
            dict(sha=SHA),
        )

    transport = make_transport(
        commits=[
            {
                "sha": SHA,
                "commit": {
                    "message": "feat: add PR detail view\n\nIncludes diffs and comments.",
                    "author": {"name": "Alice Dev", "date": "2026-12-28T09:10:00Z"},
                },
                "author": {"login": "alice"},
                "html_url": "https://evil.example/hijack",
            }
        ],
        files=[
            {
                "filename": "apps/api/pulls.py",
                "status": "modified",
                "additions": 10,
                "deletions": 2,
                "changes": 12,
                "patch": "@@ -1,3 +1,4 @@\n def f():\n-    return 1\n+    return 2\n",
                "blob_url": "https://github.com/acme/one/blob/abc/apps/api/pulls.py",
            },
            {
                "filename": "assets/logo.png",
                "previous_filename": "assets/old.png",
                "status": "renamed",
                "additions": 0,
                "deletions": 0,
                "changes": 0,
                "blob_url": "https://evil.example/blob",
            },
        ],
        comments=[
            {
                "id": 10,
                "user": {"login": "bob"},
                "author_association": "MEMBER",
                "body": "Looks solid overall!",
                "created_at": "2026-12-28T09:30:00Z",
                "html_url": "https://github.com/acme/one/pull/7#issuecomment-10",
            }
        ],
        reviews=[
            {
                "id": 20,
                "user": {"login": "bob"},
                "state": "APPROVED",
                "body": "Ship it!",
                "submitted_at": "2026-12-28T10:00:00Z",
                "commit_id": SHA,
                "html_url": "https://github.com/acme/one/pull/7#pullrequestreview-20",
            },
            {
                "id": 21,
                "user": {"login": "carol"},
                "state": "PENDING",
                "body": "Draft review should be ignored",
            },
        ],
        review_comments=[
            {
                "id": 30,
                "pull_request_review_id": 20,
                "user": {"login": "bob"},
                "body": "Nice return value.",
                "path": "apps/api/pulls.py",
                "line": 3,
                "original_line": 3,
                "side": "RIGHT",
                "diff_hunk": "@@ -1,3 +1,4 @@\n+    return 2",
                "created_at": "2026-12-28T09:55:00Z",
                "html_url": "https://github.com/acme/one/pull/7#discussion_r30",
            },
            {
                "id": 31,
                "in_reply_to_id": 30,
                "pull_request_review_id": 20,
                "user": {"login": "alice"},
                "body": "Thanks!",
                "path": "apps/api/pulls.py",
                "line": None,
                "original_line": 3,
                "side": "RIGHT",
                "diff_hunk": "@@ -1,3 +1,4 @@\n+    return 2",
                "created_at": "2026-12-28T09:56:00Z",
                "html_url": "https://evil.example/comment",
            },
        ],
    )
    login(client)
    with httpx.Client(transport=transport) as http:
        client.app.state.pulls_api = GitHubPulls(http, lambda p: "app-jwt")
        res = client.get(PROJECT + "/pulls/7/detail")
    assert res.status_code == 200
    data = res.json()
    assert data["github_available"] is True
    assert data["title"] == "Test build"
    assert data["base_ref"] == "main"
    assert data["labels"] == [
        {"name": "enhancement", "color": "a2eeef"},
        {"name": "bad-color", "color": "646661"},
    ]
    assert data["assignees"] == ["alice"]
    assert data["requested_reviewers"] == ["bob"]
    assert data["simulated_lanes"] == ["Integration preview"]
    assert len(data["runs"]) == 1 and data["runs"][0]["id"] == 900
    assert len(data["jobs"]) == 1 and data["jobs"][0]["worker"] == "vps-2"
    # Untrusted URLs are sanitized back to the repo's GitHub origin.
    assert data["commits"][0]["url"] == f"https://github.com/acme/one/commit/{SHA}"
    assert data["files"][1]["url"] == "https://github.com/acme/one/pull/7"
    assert data["review_comments"][1]["url"] == "https://github.com/acme/one/pull/7"
    assert data["review_comments"][1]["outdated"] is True
    assert len(data["reviews"]) == 1 and data["reviews"][0]["state"] == "APPROVED"
    assert len(data["comments"]) == 1 and data["comments"][0]["author_association"] == "MEMBER"


def test_pull_detail_etag_caching(client):
    send(client)
    reconcile(client)
    login(client)
    seen: list[tuple[str, str, str | None]] = []
    transport = make_transport(etag_mode=True, seen=seen)
    with httpx.Client(transport=transport) as http:
        client.app.state.pulls_api = GitHubPulls(http, lambda p: "app-jwt")
        first = client.get(PROJECT + "/pulls/7/detail")
        count_after_first = len(seen)
        # Immediate repeat within TTL is served from server cache with zero GitHub calls,
        # while still merging fresh local SQLite CI jobs.
        with client.app.state.engine.begin() as db:
            db.execute(
                text("""INSERT INTO actions_jobs(id,project,run_id,workflow,name,branch,sha,event,
                url,status,conclusion,runnable,runner,created,started,completed,seen,pull)
                VALUES(601,11,901,'CI','Fresh job','topic',:sha,'pull_request',
                'https://github.com/acme/one/actions/runs/901/job/601','in_progress',NULL,1,
                NULL,1798450100,1798450105,NULL,1798450106,7)"""),
                dict(sha=SHA),
            )
        cached = client.get(PROJECT + "/pulls/7/detail")
        assert len(seen) == count_after_first
        assert len(cached.json()["jobs"]) == 1
        assert cached.json()["jobs"][0]["name"] == "Fresh job"
        # Explicit refresh=1 bypasses the TTL and revalidates via ETag (304 Not Modified).
        refreshed = client.get(PROJECT + "/pulls/7/detail?refresh=1")
    assert first.status_code == 200 and cached.status_code == 200 and refreshed.status_code == 200
    assert refreshed.json() == cached.json()
    token_posts = [item for item in seen if item[0] == "POST"]
    assert len(token_posts) == 1
    conditional_gets = [item for item in seen if item[0] == "GET" and item[2] is not None]
    assert len(conditional_gets) == 6


def test_pull_detail_truncates_large_patches_and_caps_pagination(client):
    send(client)
    reconcile(client)
    login(client)
    huge_patch = "@@ -1,1 +1,5000 @@\n" + ("+line of generated content\n" * 12000)
    assert len(huge_patch) > MAX_PATCH_CHARS
    transport = make_transport(
        files=[
            {
                "filename": "big.lock",
                "status": "modified",
                "additions": 12000,
                "deletions": 0,
                "changes": 12000,
                "patch": huge_patch,
            }
        ],
        paginate_files=5,
    )
    with httpx.Client(transport=transport) as http:
        client.app.state.pulls_api = GitHubPulls(http, lambda p: "app-jwt")
        res = client.get(PROJECT + "/pulls/7/detail")
    assert res.status_code == 200
    data = res.json()
    assert data["files_truncated"] is True
    assert len(data["files"]) == 3
    assert data["files"][0]["patch_truncated"] is True
    assert len(data["files"][0]["patch"]) <= MAX_PATCH_CHARS


def test_pull_detail_graceful_fallback_and_new_pr_fetch(client):
    send(client)
    reconcile(client)
    login(client)

    # Without pulls_api (no private key), local PR still returns 200 with fallback metadata.
    res = client.get(PROJECT + "/pulls/7/detail")
    assert res.status_code == 200
    body = res.json()
    assert body["github_available"] is False
    assert body["github_error"] == "unavailable"
    assert body["head_sha"] == SHA

    # Missing PR without pulls_api returns 404.
    assert client.get(PROJECT + "/pulls/99/detail").status_code == 404

    # Rate limit on GitHub falls back cleanly for a locally known PR.
    with httpx.Client(transport=make_transport(pr_status=429)) as http:
        client.app.state.pulls_api = GitHubPulls(http, lambda p: "app-jwt")
        limited = client.get(PROJECT + "/pulls/7/detail")
    assert limited.status_code == 200
    assert limited.json()["github_available"] is False
    assert limited.json()["github_error"] == "rate_limited"

    # A brand-new PR on GitHub not yet synced locally still opens cleanly.
    with httpx.Client(transport=make_transport(pr_payload=full_pr_payload(number=99))) as http:
        client.app.state.pulls_api = GitHubPulls(http, lambda p: "app-jwt")
        fresh = client.get(PROJECT + "/pulls/99/detail")
    assert fresh.status_code == 200
    assert fresh.json()["number"] == 99 and fresh.json()["github_available"] is True

    # Genuine 404 for unknown PR returns 404.
    with httpx.Client(transport=make_transport(pr_status=404)) as http:
        client.app.state.pulls_api = GitHubPulls(http, lambda p: "app-jwt")
        assert client.get(PROJECT + "/pulls/99/detail").status_code == 404


def test_pull_detail_tolerates_issue_comments_403_and_rejects_bad_repo(client):
    send(client)
    reconcile(client)
    login(client)

    with httpx.Client(transport=make_transport(issue_comments_status=403)) as http:
        client.app.state.pulls_api = GitHubPulls(http, lambda p: "app-jwt")
        res = client.get(PROJECT + "/pulls/7/detail")
    assert res.status_code == 200
    assert res.json()["github_available"] is True
    assert res.json()["comments"] == []

    # Mismatched base repo id is refused (falls back to local row with provider_error).
    wrong_repo = full_pr_payload(base=dict(PR["base"], repo=dict(REPO, id=999)))
    with httpx.Client(transport=make_transport(pr_payload=wrong_repo)) as http:
        client.app.state.pulls_api = GitHubPulls(http, lambda p: "app-jwt")
        res = client.get(PROJECT + "/pulls/7/detail")
    assert res.status_code == 200
    assert res.json()["github_available"] is False
    assert res.json()["github_error"] == "provider_error"


def test_pull_detail_auth_boundaries(client):
    send(client)
    reconcile(client)
    assert client.get(PROJECT + "/pulls/7/detail").status_code == 401
    login(client, 43)
    assert client.get("/api/v1/projects/12/pulls/7/detail").status_code == 404
    assert client.get(PROJECT + "/pulls/0/detail").status_code == 404
