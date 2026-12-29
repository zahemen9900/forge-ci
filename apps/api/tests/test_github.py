import hmac
import json
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from forge_ci.config import Settings
from forge_ci.main import create_app
from sqlalchemy import text

SECRET = "fixture-only-webhook-secret-0123456789"
REPO = {"id": 11, "full_name": "acme/one"}
SHA = "a" * 40
PR = dict(
    number=7,
    title="Test build",
    state="open",
    draft=False,
    user={"login": "alice"},
    head=dict(sha=SHA, ref="topic", repo=REPO),
    base=dict(sha="b" * 40, ref="main", repo=REPO),
)
EVENT = dict(installation={"id": 1}, repository=REPO, action="opened", number=7, pull_request=PR)


@pytest.fixture
def client(migrated_app):
    cfg = Settings(
        github=dict(
            app_id=33,
            webhook_secret=SECRET,
            projects=[
                dict(
                    id=11,
                    name="acme/one",
                    installation=1,
                    members={42: "administrator", 43: "viewer", 44: "maintainer"},
                ),
                dict(id=12, name="acme/two", installation=2, members={45: "administrator"}),
            ],
        )
    )
    with TestClient(create_app(cfg), base_url="https://ci.example.test") as api:
        yield api


def send(client, data=EVENT, event="pull_request", delivery=None, alter=b""):
    raw = json.dumps(data).encode()
    headers = {
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery or str(uuid4()),
        "X-Hub-Signature-256": "sha256=" + hmac.digest(SECRET.encode(), raw, "sha256").hex(),
    }
    return client.post("/webhooks/github", content=raw + alter, headers=headers)


def rows(client, sql="select * from deliveries"):
    with client.app.state.engine.connect() as db:
        return db.execute(text(sql)).mappings().all()


def test_delivery(client):
    key = str(uuid4())
    assert send(client, alter=b" ").status_code == 401
    assert send(client, dict(EVENT, installation={"id": 2})).status_code == 403
    assert send(client, dict(EVENT, repository=dict(REPO, id=99))).status_code == 403
    assert send(client, dict(EVENT, action="edited")).status_code == 204
    assert send(client, dict(EVENT, action="completed"), event="check_run").status_code == 204
    assert send(client, dict(EVENT, number=8)).status_code == 400
    assert send(client, delivery=key).status_code == 202
    assert send(client, delivery=key).json()["duplicate"]
    assert send(client, dict(EVENT, action="closed"), delivery=key).status_code == 409
    assert len(rows(client)) == 1
    assert rows(client)[0]["status"] == "pending"
    assert send(client, alter=b"x" * 2100000).status_code == 413


def test_an_unapproved_installation_leaves_no_trace(client):
    """Anyone can install a public app, which makes GitHub send us an event."""
    stranger = dict(installation={"id": 999}, action="created", repositories=[REPO])
    assert send(client, stranger, event="installation").status_code == 403
    assert send(client, dict(EVENT, installation={"id": 999})).status_code == 403
    assert not rows(client) and not rows(client, "select * from receipts")


def test_lifecycle(client):
    assert (
        send(client, dict(installation={"id": 1}, action="suspend"), "installation").status_code
        == 202
    )
    assert rows(client, "select active from projects")[0]["active"] == 0
    assert (
        send(
            client,
            {"action": "removed", "installation": {"id": 1}, "repositories_removed": [REPO]},
            "installation_repositories",
        ).status_code
        == 202
    )


def test_push(client):
    push = dict(installation={"id": 1}, repository=REPO, ref="refs/heads/main", after=SHA)
    assert send(client, dict(push, after="bad"), "push").status_code == 400
    assert send(client, push, "push").status_code == 202
    assert rows(client)[0]["head_sha"] == SHA


def reconcile(client, prs=None, failure=None, closed=None):
    import httpx
    from forge_ci.github.sync import process_one

    def github(req):
        assert req.url.host == "api.github.com"
        if failure:
            return httpx.Response(failure, headers={"Retry-After": "30"})
        if req.method == "POST":
            assert req.url.path == "/app/installations/1/access_tokens"
            assert json.loads(req.content)["repository_ids"] == [11]
            return httpx.Response(201, json={"token": "fixture-token"})
        assert req.headers["authorization"] == "Bearer fixture-token"
        if req.url.path == "/repos/acme/one":
            return httpx.Response(200, json=REPO)
        if req.url.path.startswith("/repos/acme/one/pulls/"):
            found = (closed or {}).get(int(req.url.path.rsplit("/", 1)[1]))
            if found == 429:
                return httpx.Response(429, headers={"Retry-After": "30"})
            return httpx.Response(200, json=found) if found else httpx.Response(404)
        assert req.url.path == "/repos/acme/one/pulls"
        return httpx.Response(200, json=prs if prs is not None else [PR])

    with httpx.Client(transport=httpx.MockTransport(github)) as http:
        return process_one(
            client.app.state.engine, client.app.state.settings, http, lambda: "fixture-app"
        )


def test_sync_and_stale(client):
    assert send(client).status_code == 202
    assert reconcile(client)
    assert not reconcile(client)
    assert rows(client)[0]["executed_sha"] is None
    preview = json.loads(rows(client, "select payload from previews")[0]["payload"])
    assert preview["head_sha"] == SHA and preview["status"] == "queued"
    send(client, dict(EVENT, action="synchronize"))
    current = dict(PR, head=dict(PR["head"], sha="c" * 40))
    reconcile(client, [current])
    assert rows(client, "select head_sha from pulls")[0]["head_sha"] == "c" * 40
    assert rows(client)[-1]["head_sha"] == SHA
    assert len(rows(client, "select * from previews")) == 1
    send(client, dict(EVENT, action="closed"))
    reconcile(client, [])
    assert rows(client, "select state from pulls")[0]["state"] == "closed"


def test_closed_pull_requests_are_asked_about_until_known(client):
    send(client)
    reconcile(client)
    # GitHub refused, which must not fail the sync or claim how it ended.
    send(client)
    reconcile(client, [])
    [row] = rows(client, "select state,closed,merged from pulls")
    assert dict(row) == dict(state="closed", closed=None, merged=None)
    assert rows(client)[-1]["status"] == "done"
    ended = dict(PR, state="closed", closed_at="2026-12-28T10:00:00Z", title="Renamed")
    merged = dict(ended, merged_at="2026-12-28T10:00:00Z")
    send(client)
    reconcile(client, [], closed={7: merged})
    [row] = rows(client, "select state,closed,merged,title from pulls")
    assert row["closed"] == row["merged"] == 1798452000
    assert (row["state"], row["title"]) == ("closed", "Renamed")
    # Known now, so GitHub is not asked again.
    send(client)
    reconcile(client, [], closed={7: dict(ended, title="Asked again")})
    assert rows(client, "select title from pulls")[0]["title"] == "Renamed"
    # Reopened.
    send(client)
    reconcile(client)
    [row] = rows(client, "select state,closed,merged from pulls")
    assert dict(row) == dict(state="open", closed=None, merged=None)


def test_rate_limit_on_a_closed_pull_request_saves_the_rest_and_waits(client):
    send(client)
    reconcile(client)
    send(client)
    send(client)
    reconcile(client, [dict(PR, number=8, title="Newer")], closed={7: 429})
    assert [r["title"] for r in rows(client, "select title from pulls where state='open'")] == [
        "Newer"
    ]
    assert [r["status"] for r in rows(client)] == ["done", "done", "pending"]
    assert not reconcile(client)
    with client.app.state.engine.begin() as db:
        db.execute(text("UPDATE deliveries SET status='removed' WHERE status='pending'"))
        db.execute(text("DELETE FROM deliveries WHERE status='removed'"))
    login(client)
    # The sync itself worked.
    assert client.get(PROJECT).json()["failure"] is None
    with client.app.state.engine.begin() as db:
        db.execute(text("UPDATE deliveries SET due=0"))
    send(client)
    assert reconcile(client)


def test_refused_numbers_do_not_keep_older_ones_waiting(client):
    from forge_ci.github.sync import unknown

    send(client)
    reconcile(client)
    engine = client.app.state.engine
    with engine.begin() as db:
        for number in range(100, 140):
            db.execute(
                text("""INSERT INTO pulls SELECT project,:n,title,author,'closed',draft,head_sha,
                base_sha,ref,fork,NULL,NULL FROM pulls WHERE number=7"""),
                dict(n=number),
            )
    asked = [unknown(engine, 11, {139}) for _ in range(60)]
    assert all(len(set(a)) == 20 and a[:10] == list(range(138, 128, -1)) for a in asked)
    assert 7 in set().union(*asked)


def test_retry_and_removal(client):
    send(client)
    reconcile(client, failure=429)
    item = rows(client)[0]
    assert item["attempts"] == 1 and item["failure"] == "rate_limited"
    assert not reconcile(client)
    send(client, dict(installation={"id": 1}, action="deleted"), "installation")
    assert not reconcile(client)
    assert rows(client)[0]["status"] == "removed"


def test_limit_named_only_in_the_message():
    import httpx
    from forge_ci.github.provider import SyncFailure, checked

    body = {"message": "You have exceeded a secondary rate limit."}
    with pytest.raises(SyncFailure) as caught:
        checked(httpx.Response(403, json=body))
    assert caught.value.code == "rate_limited" and caught.value.delay >= 60


def test_refused_repository_is_closed_but_tried_again(client):
    """GitHub may need a moment to grant access after the app is installed."""
    from forge_ci.github.sync import text

    send(client)
    reconcile(client, failure=404)
    [item] = rows(client)
    assert item["status"] == "pending" and item["failure"] == "access_denied"
    assert not rows(client, "select active from projects where id=11")[0]["active"]
    with client.app.state.engine.begin() as db:
        db.execute(text("UPDATE deliveries SET due=0"))
    assert reconcile(client)
    assert rows(client, "select active from projects where id=11")[0]["active"]


def test_fork(client):
    send(client)
    reconcile(client, [dict(PR, head=dict(PR["head"], repo={"id": 92}))])
    assert rows(client, "select fork from pulls")[0]["fork"]
    assert not rows(client, "select * from previews")


def test_mocked_checks():
    import httpx
    from forge_ci.github.checks import simulate

    calls = []

    def handler(req):
        calls.append((req.method, req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"id": 71})

    simulate(
        "acme/one",
        "SDK",
        SHA,
        "https://ci.example.test/pulls",
        httpx.MockTransport(handler),
        conclusion="failure",
    )
    assert [c[0] for c in calls] == ["POST", "PATCH", "PATCH"]
    assert calls[0][2]["head_sha"] == SHA
    assert calls[1][1].endswith("/check-runs/71")
    assert calls[1][2]["status"] == "in_progress"
    assert calls[2][2]["conclusion"] == "failure"


def test_expired_claim_and_late_removal(client):
    from forge_ci.github.sync import claim, finish

    engine = client.app.state.engine
    send(client)
    old = claim(engine)
    with engine.begin() as db:
        db.execute(text("update deliveries set due=0"))
    assert reconcile(client)
    assert rows(client)[0]["attempts"] == 2
    send(client, dict(installation={"id": 1}, action="deleted"), "installation")
    finish(engine, old, client.app.state.settings.github.projects[0], [], None, None)
    assert not rows(client, "select active from projects")[0]["active"]


def login(client, uid=42, wrong=False):
    from urllib.parse import parse_qs, urlsplit

    import httpx

    settings = client.app.state.settings
    settings.public_base_url = "https://ci.example.test"
    settings.github.client_id = "fixture-client"
    from pydantic import SecretStr

    settings.github.client_secret = SecretStr("fixture-only")

    def oauth(req):
        if req.url.path == "/login/oauth/access_token":
            assert b"code_verifier=" in req.content
            return httpx.Response(200, json={"access_token": "user-fixture"})
        assert req.url.path == "/user" and req.headers["authorization"] == "Bearer user-fixture"
        return httpx.Response(200, json={"id": uid, "login": "alice"})

    client.app.state.oauth_transport = httpx.MockTransport(oauth)
    start = client.get("/api/v1/auth/github", follow_redirects=False)
    assert start.status_code == 302
    query = parse_qs(urlsplit(start.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    url = "/api/v1/auth/callback?code=abc&state=" + query["state"][0]
    if wrong:
        client.cookies.clear()
    result = client.get(url, follow_redirects=False)
    if wrong or uid == 99:
        assert result.status_code == 403
        return
    assert result.status_code == 303
    assert "HttpOnly" in result.headers["set-cookie"] and "Secure" in result.headers["set-cookie"]
    assert "Max-Age=604800" in result.headers["set-cookie"]
    assert client.get(url, follow_redirects=False).status_code == 403
    session = client.get("/api/v1/session").json()
    return {"X-CSRF-Token": session["csrf"], "Origin": settings.public_base_url}


PROJECT = "/api/v1/projects/11"


def test_auth(client):
    assert client.get("/api/v1/projects").status_code == 401
    login(client, wrong=True)
    login(client, 99)
    send(client)
    reconcile(client)
    headers = login(client, 43)
    assert len(client.get("/api/v1/projects").json()) == 1
    assert client.get("/api/v1/projects/12").status_code == 404
    r = client.get(PROJECT + "/pulls/7")
    assert r.json()["head_sha"] == SHA and r.json()["executed_sha"] is None
    assert "no-store" in r.headers["cache-control"]
    assert client.post(PROJECT + "/sync", headers=headers).status_code == 403
    assert client.post("/api/v1/auth/logout").status_code == 403
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert client.get(PROJECT).status_code == 401


def test_keys(client):
    send(client)
    reconcile(client)
    headers = login(client)
    url = PROJECT + "/credentials"
    assert client.post(url, json={"scope": "read"}).status_code == 403
    key = client.post(url, headers=headers, json={"scope": "read"}).json()
    auth = {"Authorization": "Bearer " + key["token"]}
    assert key["token"] not in str(rows(client, "select * from credentials"))
    assert client.get(PROJECT + "/pulls", headers=auth).json()[0]["number"] == 7
    assert client.get("/api/v1/projects/12", headers=auth).status_code == 404
    assert client.post(PROJECT + "/sync", headers=auth).status_code == 403
    assert client.post(url, headers=auth, json={"scope": "sync"}).status_code == 403
    rotated = client.post(url + "/" + key["id"] + "/rotate", headers=headers).json()
    assert client.get(PROJECT, headers=auth).status_code == 401
    auth = {"Authorization": "Bearer " + rotated["token"]}
    assert client.get(PROJECT, headers=auth).status_code == 200
    assert client.delete(url + "/" + rotated["id"], headers=headers).status_code == 204
    assert client.get(PROJECT, headers=auth).status_code == 401
    assert len(rows(client, "select * from audit")) >= 4


def test_maintainer(client):
    headers = login(client, 44)
    assert (
        client.post(PROJECT + "/credentials", headers=headers, json={"scope": "sync"}).status_code
        == 403
    )
    assert client.post(PROJECT + "/sync", headers=headers).status_code == 202
    reconcile(client)
    assert client.get(PROJECT + "/pulls").json()[0]["number"] == 7
    send(client, dict(installation={"id": 1}, action="suspend"), "installation")
    assert client.get(PROJECT + "/pulls").status_code == 404


def test_sync_role_and_revocation(client):
    headers = login(client)
    key = client.post(PROJECT + "/credentials", headers=headers, json={"scope": "sync"}).json()
    auth = {"Authorization": "Bearer " + key["token"], "Idempotency-Key": "refresh"}
    assert client.post(PROJECT + "/sync", headers=auth).status_code == 202
    assert client.post(PROJECT + "/sync", headers=auth).json()["duplicate"]
    assert len(rows(client)) == 1
    client.app.state.settings.github.projects[0].members[42] = "viewer"
    assert client.post(PROJECT + "/sync", headers=auth).status_code == 403
    assert client.post(PROJECT + "/sync", headers=headers).status_code == 403


def test_state_replay_and_expiration(client):
    headers = login(client)
    assert (
        client.post(
            PROJECT + "/sync", headers={**headers, "Origin": "https://bad.example"}
        ).status_code
        == 403
    )
    with client.app.state.engine.begin() as db:
        db.execute(text("update sessions set expires=0"))
    assert client.get(PROJECT).status_code == 401


@pytest.mark.integration
def test_background_signed_delivery_to_private_list(client, monkeypatch, tmp_path):
    import time

    import httpx
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "test.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    cfg = client.app.state.settings
    cfg.github.private_key = pem
    seen = []

    def provider(http, req, **kwargs):
        if req.url.host != "api.github.com" or req.url.path == "/user":
            return real_send(http, req, **kwargs)
        seen.append(req.url.path)
        if req.method == "POST":
            claims = jwt.decode(
                req.headers["authorization"].split()[1], key.public_key(), algorithms=["RS256"]
            )
            assert claims["iss"] == "33"
            return httpx.Response(201, json={"token": "fixture"}, request=req)
        if req.url.path == "/repos/acme/one":
            return httpx.Response(200, json=REPO, request=req)
        assert req.url.path == "/repos/acme/one/pulls"
        return httpx.Response(200, json=[PR], request=req)

    real_send = httpx.Client.send
    monkeypatch.setattr(httpx.Client, "send", provider)
    assert send(client).status_code == 202
    with TestClient(create_app(cfg), base_url="https://ci.example.test") as restarted:
        login(restarted)
        for _ in range(100):
            if rows(client)[0]["status"] == "done":
                break
            time.sleep(0.05)
        assert restarted.get(PROJECT + "/pulls").json()[0]["simulated_lanes"] == [
            "Integration preview"
        ]
        assert len(seen) == 3


@pytest.mark.integration
def test_baseline_upgrade_preserves_data(tmp_path, monkeypatch):
    import sqlite3

    from alembic import command
    from forge_ci.migrations import migration_config

    file = tmp_path / "initial.db"
    monkeypatch.setenv("FORGE_CI_DATABASE_PATH", str(file))
    cfg = migration_config()
    command.upgrade(cfg, "0001_baseline")
    with sqlite3.connect(file) as db:
        db.execute("CREATE TABLE existing_data(value TEXT)")
        db.execute("INSERT INTO existing_data VALUES ('preserved')")
    command.upgrade(cfg, "head")
    assert db.execute("SELECT value FROM existing_data").fetchone() == ("preserved",)
    db.close()


def test_renamed_removal(client):
    send(client)
    reconcile(client)
    login(client)
    assert client.get(PROJECT + "/pulls/7").status_code == 200
    removed = dict(
        installation={"id": 1},
        action="removed",
        repositories_removed=[dict(REPO, full_name="new/owner")],
    )
    assert send(client, removed, "installation_repositories").status_code == 202
    assert client.get(PROJECT + "/pulls/7").status_code == 404


def test_renamed_repository_denied(client):
    send(client)
    reconcile(client)
    send(client)
    reconcile(client, failure=301)
    assert not rows(client, "SELECT active FROM projects")[0]["active"]


@pytest.mark.parametrize("lanes", [["unit", "unit"], [" "], [""], ["unit", "unit "]])
def test_invalid_lanes(lanes):
    from forge_ci.github.settings import Project
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Project(id=11, name="acme/one", installation=1, members={}, lanes=lanes)


def test_shared_cooldown(client):
    send(client)
    send(client)
    reconcile(client, failure=429)
    assert not reconcile(client)
    assert [r["attempts"] for r in rows(client)] == [1, 0]
    with client.app.state.engine.begin() as db:
        db.execute(text("UPDATE deliveries SET due=0"))
    assert reconcile(client)
    assert reconcile(client)


def test_sign_in_lasts_seven_days(client):
    login(client)
    with client.app.state.engine.begin() as db:
        left = db.scalar(text("SELECT max(expires) FROM sessions")) - time.time()
        assert 7 * 86400 - 60 < left <= 7 * 86400
        assert client.get("/api/v1/projects").status_code == 200
        db.execute(text("UPDATE sessions SET expires=:now"), {"now": int(time.time())})
    assert client.get("/api/v1/projects").status_code == 401


@pytest.mark.parametrize(
    ("path", "help_text"),
    [
        ("local?token=invalid-secret", "forge open"),
        ("callback?error=invalid-secret", "Try signing in again"),
    ],
)
def test_browser_login_errors_are_actionable_and_private(client, path, help_text):
    url = "/api/v1/auth/" + path
    api = client.get(url)
    assert api.status_code in (403, 422) and api.json()["error"]
    browser = client.get(url, headers={"Accept": "text/html,application/xhtml+xml"})
    assert browser.status_code == api.status_code
    assert browser.headers["content-type"].startswith("text/html")
    assert "no-store" in browser.headers["cache-control"]
    assert browser.headers["referrer-policy"] == "no-referrer"
    assert "invalid-secret" not in browser.text
    assert help_text in browser.text
