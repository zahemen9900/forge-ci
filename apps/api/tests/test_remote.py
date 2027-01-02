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


def test_another_server_does_not_inherit_the_state_of_the_old_one(forge):
    engine = forge.app.state.engine
    login(forge)
    remote.add(engine, worker())
    assert post(forge, "/poll", READY, token=SECOND).is_success
    body = {"caches": [{"project": 11, "size": 20}]}
    assert post(forge, "/usage", body, token=SECOND).is_success

    def state():
        cache = forge.get("/api/v1/storage?project_id=11").json()["cache"]
        return cache, remote.listing(engine)[0]["online"]

    assert state() == (20, True)
    # Repairing the same server keeps its token, so its figures stay true.
    remote.add(engine, worker())
    assert state() == (20, True)
    remote.add(engine, worker(token="fixture-runner-" + "q" * 40))
    assert state() == (None, False)


@pytest.mark.parametrize(("path", "body"), [("/poll", READY), ("/usage", {"caches": []})])
def test_a_worker_removed_during_its_request_leaves_nothing(forge, monkeypatch, path, body):
    engine = forge.app.state.engine
    remote.add(engine, worker())
    find = remote.find

    def removed_after_the_first_look(db, digest):
        found = find(db, digest)
        monkeypatch.setattr(remote, "find", find)
        assert remote.remove(engine, "vps-2")
        return found

    monkeypatch.setattr(remote, "find", removed_after_the_first_look)
    assert post(forge, path, body, token=SECOND).status_code == 401
    with engine.connect() as db:
        assert not db.execute(text("SELECT 1 FROM workers WHERE id='vps-2'")).all()


def test_names_and_servers_stay_separate(forge):
    engine = forge.app.state.engine
    with engine.begin() as db:
        db.execute(
            text("INSERT INTO workers(id,project,last_seen,info) VALUES('by-hand',0,1,:info)"),
            dict(info=remote.UNSEEN),
        )
    with pytest.raises(remote.Taken, match="different name"):
        remote.add(engine, worker("by-hand"))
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


def choose(api, name, action="prefer"):
    return api.post(
        f"/api/v1/workers/{name}/{action}?project_id=11",
        headers=login(api),
    )


def take(api, token):
    return post(api, "/poll", READY, token=token).json()["runner"]


def pair(api):
    """Two free workers that have both been seen."""
    remote.add(api.app.state.engine, worker())
    assert take(api, TOKEN) is None and take(api, SECOND) is None


def test_the_main_server_goes_first_when_both_are_free(forge):
    pair(forge)
    forge.fake.add(1)
    poll(forge)
    assert take(forge, SECOND) is None
    assert take(forge, TOKEN)
    # A busy main server does not hold back the next job.
    forge.fake.add(2)
    poll(forge)
    assert take(forge, SECOND)


def test_another_worker_takes_the_second_job_at_once(forge):
    pair(forge)
    forge.fake.add(1)
    forge.fake.add(2)
    poll(forge)
    assert take(forge, SECOND)
    assert take(forge, TOKEN)


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE workers SET mode='paused' WHERE id='vps'",
        "UPDATE workers SET last_seen=last_seen-16 WHERE id='vps'",
        "UPDATE workers SET info=json_set(info,'$.ready',json('false')) WHERE id='vps'",
        """INSERT INTO runners(id,project,worker,status,started,expires,deadline,ended)
        VALUES('f',11,'vps','infrastructure_error',1,1,1,unixepoch()-5)""",
    ],
)
def test_nobody_waits_for_a_main_server_that_cannot_work(forge, change):
    pair(forge)
    forge.fake.add(1)
    poll(forge)
    with forge.app.state.engine.begin() as db:
        db.execute(text(change))
    assert take(forge, SECOND)


def test_an_administrator_chooses_the_preferred_server(forge):
    pair(forge)
    assert choose(forge, "vps-2").is_success
    assert {k: w["preferred"] for k, w in listed(forge).items()} == {"vps": False, "vps-2": True}
    forge.fake.add(1)
    poll(forge)
    assert take(forge, TOKEN) is None
    # Without a preference, the first to ask gets the job.
    assert choose(forge, "vps-2", "unprefer").is_success
    assert take(forge, TOKEN)
    assert choose(forge, "nobody").status_code == 404


def test_removing_the_preferred_worker_prefers_the_main_server_again(forge):
    pair(forge)
    assert choose(forge, "vps-2").is_success
    assert remote.remove(forge.app.state.engine, "vps-2")
    assert listed(forge)["vps"]["preferred"]
