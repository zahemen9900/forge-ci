import hmac
import json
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


def reconcile(client, prs=None, failure=None):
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


def test_retry_and_removal(client):
    send(client)
    reconcile(client, failure=429)
    item = rows(client)[0]
    assert item["attempts"] == 1 and item["failure"] == "rate_limited"
    assert not reconcile(client)
    send(client, dict(installation={"id": 1}, action="deleted"), "installation")
    assert not reconcile(client)
    assert rows(client)[0]["status"] == "removed"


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
