import hashlib
import io
import tarfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from forge_ci.main import create_app
from forge_ci.scheduler.config import Scheduler
from forge_contracts.jobs import Pipeline
from pydantic import ValidationError
from sqlalchemy import text
from test_github import PROJECT, SHA, login, reconcile, send
from test_github import client as client

IMAGE = "example.invalid/fixture@sha256:" + "c" * 64
TOKEN = "fixture-worker-" + "x" * 40
RUNS = PROJECT + "/runs"
INTERNAL = "/internal/v1"
STEP = dict(name="check", run="forge-smoke")
JOB = dict(id="unit", name="Unit", image=IMAGE, steps=[STEP])
PIPE = dict(id="ci", name="CI", version=1, jobs=[JOB])
WORKER = dict(capabilities=["linux"], ready=True, reason="ok", free_mb=64000)


@pytest.mark.parametrize(
    "jobs",
    [
        [dict(JOB, image="test:latest")],
        [dict(JOB, steps=[dict(STEP, cwd="../bad")])],
        [JOB, JOB],
        [dict(JOB, needs=["unit"])],
        [dict(JOB, needs=["absent"])],
        [dict(JOB, privileged=True)],
        [dict(JOB, memory_mb=8192)],
        [dict(JOB, matrix={"X": [str(n) for n in range(100)]})],
        [dict(JOB, junit=["/tmp/report"])],
    ],
)
def test_invalid_pipeline(jobs):
    with pytest.raises(ValidationError):
        Pipeline.model_validate(dict(PIPE, jobs=jobs))


def setup_api(client, tmp_path, jobs=None, approval=False):
    cfg = client.app.state.settings
    source = tmp_path / "fixture.tar"
    with tarfile.open(source, "w") as tar:
        info = tarfile.TarInfo("message.txt")
        data = b"forge fixture\n"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    cfg.scheduler = Scheduler.model_validate(
        dict(
            root=tmp_path / "evidence",
            projects=[
                dict(
                    id=11,
                    installation=1,
                    sources={
                        SHA: dict(
                            path=source, digest=hashlib.sha256(source.read_bytes()).hexdigest()
                        )
                    },
                    pipelines=[dict(PIPE, jobs=jobs or [JOB], approval=approval)],
                )
            ],
            workers=[
                dict(
                    id="local", project=11, token_digest=hashlib.sha256(TOKEN.encode()).hexdigest()
                )
            ],
        )
    )
    send(client)
    reconcile(client)
    return create_app(cfg)


@pytest.fixture
def forge(client, tmp_path):
    with TestClient(setup_api(client, tmp_path), base_url="https://ci.example.test") as api:
        yield api


def trigger(api, headers, **changes):
    spec = api.get(PROJECT + "/pipelines").json()[0]
    return api.post(
        RUNS,
        headers=headers,
        json=dict(
            dict(number=7, sha=SHA, pipeline="ci", pipeline_digest=spec["digest"]), **changes
        ),
    )


def post(api, route, body=None, token=TOKEN):
    return api.post(INTERNAL + route, headers={"Authorization": "Bearer " + token}, json=body or {})


def attempt(api):
    assert post(api, "/register", WORKER).is_success
    job = post(api, "/claim").json()
    base = "/attempts/" + job["attempt_id"]
    assert post(api, base + "/start").is_success
    return job, base


def result(state="succeeded"):
    return dict(
        status=state,
        steps=[dict(name="check", status=state, exit_code=0 if state == "succeeded" else 1)],
        outputs={},
    )


def test_exact_identity_and_fork(forge):
    headers = login(forge)
    assert trigger(forge, headers, sha="e" * 40).status_code == 409
    assert trigger(forge, headers, pipeline_digest="0" * 64).status_code == 409
    with forge.app.state.engine.begin() as db:
        db.execute(text("UPDATE pulls SET fork=1"))
    assert trigger(forge, headers).status_code == 403


def test_serial_and_fencing(forge):
    headers = login(forge)
    run = trigger(forge, headers).json()
    assert run["status"] == "queued"
    post(forge, "/register", WORKER)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: post(forge, "/claim"), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 204]
    lease = next(r.json() for r in responses if r.status_code == 200)
    stale = "/attempts/" + lease["attempt_id"]
    with forge.app.state.engine.begin() as db:
        db.execute(text("UPDATE attempts SET expires=0"))
    new, base = attempt(forge)
    assert new["attempt_id"] != lease["attempt_id"]
    assert post(forge, stale + "/finish", result()).status_code == 409
    for _ in range(2):
        assert post(forge, base + "/finish", result()).is_success
    final = forge.get("/api/v1/runs/" + run["id"]).json()
    assert final["status"] == "succeeded"
    assert len(final["jobs"][0]["attempts"]) == 2


def test_matrix_and_approval(client, tmp_path):
    jobs = [
        dict(JOB, matrix={"PYTHON": ["311", "312"]}),
        dict(JOB, id="build", name="Build", needs=["unit"]),
    ]
    with TestClient(
        setup_api(client, tmp_path, jobs, True), base_url="https://ci.example.test"
    ) as api:
        headers = login(api, 44)
        run = trigger(api, headers).json()
        assert run["status"] == "blocked"
        path = "/api/v1/runs/" + run["id"]
        body = dict(sha=SHA, pipeline_digest=run["pipeline_digest"])
        assert api.post(path + "/approve", json=body, headers=headers).status_code == 403
        headers = login(api)
        assert api.post(path + "/approve", json=body, headers=headers).is_success
        job, base = attempt(api)
        assert job["job"]["env"]["PYTHON"] == "311"
        assert post(api, base + "/finish", result("failed")).is_success
        _, base = attempt(api)
        assert post(api, base + "/finish", result()).is_success
        final = api.get(path).json()
        assert final["status"] == "failed" and final["jobs"][-1]["status"] == "skipped"
        retry = api.post(path + "/retry", json={}, headers=headers).json()
        assert retry["id"] != run["id"] and retry["status"] == "blocked"


def test_pressure_pause_cancel(forge):
    h = login(forge)
    h["Idempotency-Key"] = "abc"
    run = trigger(forge, h).json()
    assert trigger(forge, h).json() == run
    assert post(forge, "/register", WORKER, token="bad").status_code == 401
    post(forge, "/register", dict(WORKER, free_mb=51200))
    assert post(forge, "/claim").status_code == 204
    for mode in ["pause", "drain", "resume"]:
        assert forge.post(f"/api/v1/workers/local/{mode}?project_id=11", headers=h).is_success
        post(forge, "/heartbeat", WORKER)
        if mode != "resume":
            assert post(forge, "/claim").status_code == 204
    _, base = attempt(forge)
    assert post(forge, base + "/heartbeat").is_success
    assert forge.post("/api/v1/runs/" + run["id"] + "/cancel", headers=h).is_success
    assert post(forge, base + "/heartbeat").status_code == 409
    assert post(forge, base + "/finish", result()).status_code == 409
