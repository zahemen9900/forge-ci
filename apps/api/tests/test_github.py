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
