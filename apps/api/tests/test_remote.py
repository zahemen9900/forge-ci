"""Workers on other servers."""

import hashlib
import io
import json

import pytest
from forge_ci import admin
from forge_ci.actions import remote
from pydantic import ValidationError
from sqlalchemy import text
from test_actions import READY, TOKEN, poll, post
from test_actions import forge as forge
from test_github import client as client
from test_github import login

SECOND = "fixture-runner-" + "z" * 40


def worker(name="vps-2", token=SECOND):
    digest = hashlib.sha256(token.encode()).hexdigest()
    return remote.Remote(id=name, token_digest=digest)


def listed(api):
    return {w["id"]: w for w in api.get("/api/v1/workers?project_id=11").json()}


def test_an_added_worker_runs_jobs_without_a_restart(forge):
    engine = forge.app.state.engine
    assert post(forge, "/poll", READY, token=SECOND).status_code == 401
    remote.add(engine, worker())
    login(forge)
    # It is visible before its first contact.
    assert (
        listed(forge)["vps-2"] | {"last_seen": 0, "online": False, "remote": True}
        == (listed(forge)["vps-2"])
    )
    forge.fake.add(1)
    forge.fake.add(2)
    poll(forge)
    first = post(forge, "/poll", READY).json()["runner"]
    second = post(forge, "/poll", READY, token=SECOND).json()["runner"]
    assert first and second and first["id"] != second["id"]
    assert post(forge, f"/{second['id']}/heartbeat", token=SECOND).is_success
    # A worker cannot touch a job that another worker runs.
    assert post(forge, f"/{first['id']}/heartbeat", token=SECOND).status_code == 404
    found = listed(forge)
    assert (found["vps-2"]["online"], found["vps"]["remote"]) == (True, False)


def test_a_removed_worker_loses_access_and_its_job_ends(forge):
    engine = forge.app.state.engine
    remote.add(engine, worker())
    forge.fake.add(1)
    poll(forge)
    runner = post(forge, "/poll", READY, token=SECOND).json()["runner"]
    assert remote.remove(engine, "vps-2")
    assert post(forge, "/poll", READY, token=SECOND).status_code == 401
    assert (
        post(forge, f"/{runner['id']}/finish", {"status": "succeeded"}, SECOND).status_code == 401
    )
    poll(forge)
    assert forge.fake.deleted
    login(forge)
    assert "vps-2" not in listed(forge)
    assert not remote.remove(engine, "vps-2")


def test_storage_adds_up_every_worker_until_one_is_removed(forge):
    engine = forge.app.state.engine

    def report(token, size):
        assert post(forge, "/poll", READY, token=token).is_success
        body = {"caches": [{"project": 11, "size": size}]}
        assert post(forge, "/usage", body, token=token).is_success

    def stored():
        found = forge.get("/api/v1/storage?project_id=11").json()
        return found["cache"], found["unmeasured"]

    login(forge)
    remote.add(engine, worker())
    report(TOKEN, 100)
    assert stored() == (100, 1)
    report(SECOND, 20)
    assert stored() == (120, 0)
    assert remote.remove(engine, "vps-2")
    assert stored() == (100, 0)
    # A new server with the old name starts without the old figures.
    remote.add(engine, worker())
    assert stored() == (100, 1)


def test_adding_a_worker_again_replaces_its_token_and_keeps_its_mode(forge):
    engine = forge.app.state.engine
    remote.add(engine, worker())
    with engine.begin() as db:
        db.execute(text("UPDATE workers SET mode='paused' WHERE id='vps-2'"))
    renewed = "fixture-runner-" + "q" * 40
    remote.add(engine, worker(token=renewed))
    assert post(forge, "/poll", READY, token=SECOND).status_code == 401
    assert post(forge, "/poll", READY, token=renewed).json()["mode"] == "paused"


def test_names_and_servers_stay_separate(forge):
    engine = forge.app.state.engine
    with pytest.raises(remote.Taken, match="different name"):
        remote.add(engine, worker("vps"))
    remote.add(engine, worker())
    with pytest.raises(remote.Taken, match="already connected as vps-2"):
        remote.add(engine, worker("vps-3"))


@pytest.mark.parametrize(
    "change",
    [
        dict(id="Two words"),
        dict(id="-x"),
        dict(id="a\nb"),
        dict(token_digest="short"),
        dict(extra=1),
    ],
)
def test_names_and_digests_are_checked(change):
    with pytest.raises(ValidationError):
        remote.Remote.model_validate(worker().model_dump() | change)


def test_owner_commands(forge, monkeypatch):
    monkeypatch.setattr(admin, "Settings", lambda: forge.app.state.settings)

    def send(value):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(value)))

    send(worker().model_dump())
    assert admin.workers("worker-add", "") == ""
    found = json.loads(admin.workers("workers", ""))
    assert [(w["id"], w["mode"], w["online"]) for w in found] == [("vps-2", "active", False)]
    send(worker("vps").model_dump())
    with pytest.raises(admin.Refused, match="different name"):
        admin.workers("worker-add", "")
    assert admin.workers("worker-remove", "vps-2") == ""
    with pytest.raises(admin.Refused, match="no extra worker"):
        admin.workers("worker-remove", "vps-2")
