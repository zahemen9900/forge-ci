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
WORKER = dict(capabilities=["linux"], ready=True, reason="ok", free_mb=8000)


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
    post(forge, "/register", dict(WORKER, free_mb=511))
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


@pytest.mark.integration
def test_real_fixture(client, tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "worker/tests"))
    from forge_worker import Worker
    from synthetic import Synthetic

    jobs = [dict(JOB, artifacts=["result.txt"], junit=["junit.xml"], outputs={"count": "integer"})]
    with TestClient(setup_api(client, tmp_path, jobs), base_url="https://ci.example.test") as api:
        run = trigger(api, login(api)).json()
        api.headers["Authorization"] = "Bearer " + TOKEN
        assert Worker(api, Synthetic(), ("linux",)).once()
        del api.headers["Authorization"]
        route = "/api/v1/runs/" + run["id"]
        final = api.get(route).json()
        assert final["status"] == "succeeded", final
        artifacts = api.get(route + "/artifacts").json()
        assert len(artifacts) == 2
        report = next(x for x in artifacts if x["junit"])
        assert report["junit"] == {"tests": 1, "failures": 0}
        file = next(x for x in artifacts if not x["junit"])
        assert (
            api.get("/api/v1/artifacts/" + file["id"] + "/download").content == b"forge fixture\n"
        )
        job = final["jobs"][0]
        logs = "/api/v1/jobs/" + job["id"] + "/logs"
        params = {"attempt_id": job["attempts"][0]["id"]}
        assert api.get(logs, params=params).json()[0]["text"] == "forge fixture\n"
        stream = api.get(logs + "/stream", params=params, headers={"Last-Event-ID": "1"}).text
        assert "event: end" in stream and "forge fixture" not in stream


def test_logs(forge):
    trigger(forge, login(forge))
    job, base = attempt(forge)
    log = dict(step="check", seq=1, text="TOKEN=superprivate bearer abc123\n")
    for _ in range(2):
        assert post(forge, base + "/logs", log).is_success
    for changes in [dict(seq=3), dict(text="changed\n")]:
        assert post(forge, base + "/logs", dict(log, **changes)).status_code == 409
    route = "/api/v1/jobs/" + job["job_id"] + "/logs?attempt_id=" + job["attempt_id"]
    data = forge.get(route).json()
    assert len(data) == 1 and "superprivate" not in str(data) and "abc123" not in str(data)
    assert post(forge, base + "/artifacts", dict(path="../passwd", data="")).status_code == 422
    assert post(forge, base + "/artifacts", dict(path="private", data="")).status_code == 409


def test_evidence_is_private_and_bounded(forge, monkeypatch):
    from forge_ci.scheduler import evidence

    headers = login(forge)
    trigger(forge, headers)
    job, base = attempt(forge)
    entry = dict(step="check", seq=1, text="hello\n")
    assert post(forge, base + "/logs", dict(entry, step="other")).status_code == 409
    assert post(forge, base + "/logs", entry).is_success
    monkeypatch.setattr(evidence, "ATTEMPT_LOG", 6)
    assert post(forge, base + "/logs", dict(entry, seq=2)).is_success
    assert post(forge, base + "/logs", dict(entry, seq=3)).is_success
    route = f"/api/v1/jobs/{job['job_id']}/logs"
    params = dict(attempt_id=job["attempt_id"])
    assert [r["seq"] for r in forge.get(route, params=params).json()] == [1]
    assert forge.get("/api/v1/storage?project_id=11").json()["logs"] == 6
    assert forge.get(route, params=dict(attempt_id="0" * 32)).status_code == 404
    forge.cookies.clear()
    for suffix in ("/logs", "/logs/stream"):
        assert forge.get(route.removesuffix("/logs") + suffix, params=params).status_code == 401
    for suffix in ("", "/artifacts"):
        assert forge.get(f"/api/v1/runs/{job['run_id']}" + suffix).status_code == 401
    login(forge, 45)
    for suffix in ("", "/stream"):
        assert forge.get(route + suffix, params=params).status_code == 404
    assert forge.get(f"/api/v1/runs/{job['run_id']}/artifacts").status_code == 404


def test_old_evidence_makes_room_but_live_evidence_does_not(forge):
    headers = login(forge)
    cfg = forge.app.state.settings.scheduler
    cfg.logs_bytes = 8
    trigger(forge, headers)
    first, base = attempt(forge)
    entry = dict(step="check", seq=1, text="hello\n")
    assert post(forge, base + "/logs", entry).is_success
    assert post(forge, base + "/logs", dict(entry, seq=2)).status_code == 507
    assert post(forge, base + "/finish", result("failed")).is_success
    trigger(forge, headers)
    second, base = attempt(forge)
    assert post(forge, base + "/logs", entry).is_success
    files = {f.name for f in (cfg.root / "log").iterdir()}
    assert files == {second["attempt_id"]} and first["attempt_id"] not in files


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        (b'<testsuite tests="1"><testcase name="a"/></testsuite>', (1, 0)),
        (
            b"<testsuites><testsuite><testcase><failure/></testcase></testsuite></testsuites>",
            (1, 1),
        ),
        (b'<testsuite tests="0" errors="1"/>', (0, 1)),
        (b'<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', None),
        (b"<html/>", None),
        (b"broken", None),
    ],
)
def test_junit(report, expected):
    import json

    from fastapi import HTTPException
    from forge_ci.scheduler.evidence import junit

    if expected is None:
        with pytest.raises(HTTPException):
            junit(report)
    else:
        assert tuple(json.loads(junit(report)).values()) == expected


def test_server_metrics_require_project_admin(forge):
    url = "/api/v1/projects/11/server"
    assert forge.get(url).status_code == 401
    login(forge, 44)
    assert forge.get(url).status_code == 403
    login(forge)
    assert forge.get("/api/v1/projects/999/server").status_code == 404
    response = forge.get(url)
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    metrics = response.json()
    assert metrics["disk_total"] >= metrics["disk_free"] > 0
    assert metrics["system"]
    assert set(metrics) == {
        "system",
        "architecture",
        "uptime",
        "cpus",
        "load",
        "disk_free",
        "disk_total",
        "memory_available",
        "memory_total",
    }
