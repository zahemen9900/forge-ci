import hashlib
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from forge_ci.actions import state
from forge_ci.actions.config import Actions
from forge_ci.actions.provider import PERMISSIONS, GitHubActions
from forge_ci.github.auth import login_link
from forge_ci.main import create_app
from sqlalchemy import text
from test_github import PROJECT, REPO, SHA, login, reconcile, send
from test_github import client as client

TOKEN = "fixture-runner-" + "x" * 40
READY = dict(capabilities=["linux"], ready=True, reason="ready", free_mb=9000)


class FakeGitHub:
    def __init__(self):
        self.private = True
        self.jobs = {}
        self.runners = {}
        self.deleted = []
        self.busy = False
        self.fail = 0
        self.fork = False
        self.requests = []

    def add(self, number, labels=("self-hosted", "forge"), status="queued", **changes):
        self.jobs[number] = (
            dict(
                id=number,
                run_id=100,
                workflow_name="Tests",
                name=f"Job {number}",
                head_branch="topic",
                head_sha=SHA,
                html_url=f"https://github.com/acme/one/actions/runs/100/job/{number}",
                status=status,
                conclusion=None,
                labels=list(labels),
                runner_name=None,
                created_at=f"2026-12-27T00:00:{number:02}Z",
                started_at=None,
                completed_at=None,
            )
            | changes
        )

    def __call__(self, req):
        assert req.url.host == "api.github.com"
        path, body = req.url.path, json.loads(req.content or "{}")
        self.requests.append((req.method, path, body))
        if path.endswith("/access_tokens"):
            assert body == {
                "repository_ids": [11 if "/1/" in path else 12],
                "permissions": PERMISSIONS,
            }
            if "/2/" in path:
                return httpx.Response(404)
            return httpx.Response(201, json=dict(token="t", expires_at="2036-01-01T00:00:00Z"))
        assert req.headers["authorization"] == "Bearer t"
        if self.fail:
            return httpx.Response(self.fail)
        path = path.removeprefix("/repos/acme/one")
        if path == "":
            if req.headers.get("if-none-match") == str(self.private):
                return httpx.Response(304)
            return httpx.Response(
                200, json=dict(REPO, private=self.private), headers={"ETag": str(self.private)}
            )
        if path == "/actions/runs":
            jobs = [j for j in self.jobs.values() if j["status"] == req.url.params["status"]]
            head = {"id": 99 if self.fork else 11}
            runs = [dict(id=100, event="push", head_repository=head)] if jobs else []
            return httpx.Response(200, json={"workflow_runs": runs})
        if path == "/actions/runs/100/jobs":
            return httpx.Response(200, json={"jobs": list(self.jobs.values())})
        if path.startswith("/actions/jobs/"):
            job = self.jobs.get(int(path.rsplit("/", 1)[1]))
            return httpx.Response(200, json=job) if job else httpx.Response(404)
        if path == "/actions/runners/generate-jitconfig":
            number = len(self.runners) + 1
            self.runners[number] = body
            return httpx.Response(
                201, json=dict(runner={"id": number}, encoded_jit_config="c2VjcmV0LWNvbmZpZw==")
            )
        number = int(path.rsplit("/", 1)[1])
        if req.method == "DELETE":
            self.deleted.append(number)
            return httpx.Response(204)
        return httpx.Response(200, json={"busy": self.busy})


@pytest.fixture
def forge(client):
    cfg = client.app.state.settings
    cfg.actions = Actions(
        workers=[dict(id="vps", token_digest=hashlib.sha256(TOKEN.encode()).hexdigest())]
    )
    send(client)
    reconcile(client)
    fake = FakeGitHub()
    with TestClient(create_app(cfg), base_url="https://ci.example.test") as api:
        with httpx.Client(transport=httpx.MockTransport(fake)) as http:
            api.app.state.actions_api = GitHubActions(http, lambda p: "app-jwt")
            api.fake = fake
            yield api


def poll(api):
    app = api.app.state
    return state.poll(app.engine, app.settings.github, app.settings.actions, app.actions_api)


def post(api, route, body=None, token=TOKEN):
    return api.post(
        "/internal/v1/runners" + route,
        headers={"Authorization": "Bearer " + token},
        json=body or {},
    )


def grant(api, **changes):
    response = post(api, "/poll", READY | changes)
    assert response.is_success
    return response.json()["runner"]


def shift(api, seconds):
    """Age every recorded time instead of sleeping."""
    with api.app.state.engine.begin() as db:
        db.execute(
            text("UPDATE runners SET started=started-:s,expires=expires-:s,ended=ended-:s"),
            dict(s=seconds),
        )


def test_quiet_repositories_are_read_less_often(forge):
    app = forge.app.state
    api = app.actions_api

    def cycle():
        before = dict(api.polled)
        args = (app.engine, app.settings.github, app.settings.actions, api, 1000)
        failures = state.poll(*args)
        return {p for p in api.polled if api.polled[p] != before.get(p)}, failures

    assert cycle() == ({11, 12}, {12: "access_denied"})
    # A skipped repository keeps its last known failure.
    assert cycle() == (set(), {12: "access_denied"})
    forge.fake.add(1)
    poll(forge)
    assert cycle()[0] == {11}


def test_repositories_with_jobs_are_listed_first(forge):
    """The dashboard opens the first one, which should not be an empty page."""
    github = forge.app.state.settings.github
    github.projects = github.projects[::-1]
    github.projects[0].members = github.projects[1].members
    link = login_link(forge.app.state.engine, github)
    with TestClient(forge.app, base_url="http://127.0.0.1:8421") as local:
        local.get(link)

        def listed():
            return [p["id"] for p in local.get("/api/v1/projects").json()]

        assert listed() == [12, 11]
        forge.fake.add(1)
        poll(forge)
        assert listed() == [11, 12]


def test_projects_say_whether_ci_has_run(forge):
    """The repository menu shows only these. Old history is removed, but not this fact."""
    login(forge)

    def used():
        listed = {p["id"]: p["has_runs"] for p in forge.get("/api/v1/projects").json()}
        assert forge.get(PROJECT).json()["has_runs"] is listed[11]
        return listed[11]

    assert used() is False
    forge.fake.add(1)
    forge.fake.add(2)
    poll(forge)
    assert used() is True
    for number in (1, 2):
        forge.fake.jobs[number].update(status="completed", conclusion="success")
    poll(forge)
    with forge.app.state.engine.begin() as db:
        db.execute(text("UPDATE actions_jobs SET seen=seen-:s"), dict(s=state.KEEP + 60))
    poll(forge)
    assert used() is True
    assert [j["id"] for j in forge.get(PROJECT + "/actions").json()["jobs"]] == [2]


def test_one_job_from_queue_to_result(forge):
    forge.fake.add(2)
    forge.fake.add(1)
    assert poll(forge) == {12: "access_denied"}
    first = grant(forge)
    assert forge.fake.runners[1] == dict(
        name="forge-" + first["id"],
        runner_group_id=1,
        labels=["self-hosted", "linux", "x64", "forge"],
        work_folder="_work",
    )
    assert grant(forge) is None
    assert post(forge, f"/{first['id']}/heartbeat").json() == {"cancel": False}
    forge.fake.jobs[1].update(
        status="in_progress", runner_name="forge-" + first["id"], started_at="2026-12-27T00:01:00Z"
    )
    poll(forge)
    forge.fake.jobs[1].update(
        status="completed", conclusion="success", completed_at="2026-12-27T00:02:00Z"
    )
    assert post(forge, f"/{first['id']}/finish", {"status": "succeeded"}).is_success
    assert post(forge, f"/{first['id']}/finish", {"status": "succeeded"}).status_code == 409
    # The mirror still predates the finished runner.
    assert grant(forge) is None
    shift(forge, 5)
    poll(forge)
    assert forge.fake.deleted == [1]
    assert grant(forge)["id"] != first["id"]
    login(forge)
    data = forge.get(PROJECT + "/actions").json()
    assert data["enabled"] and data["runs_on"] == ["self-hosted", "forge"]
    assert [(j["id"], j["status"], j["conclusion"]) for j in data["jobs"]] == [
        (2, "queued", None),
        (1, "completed", "success"),
    ]


def test_configuration_is_never_stored(forge):
    forge.fake.add(1)
    poll(forge)
    assert grant(forge)["config"] == "c2VjcmV0LWNvbmZpZw=="
    with forge.app.state.engine.connect() as db:
        dump = "\n".join(db.connection.driver_connection.iterdump())
    assert "c2VjcmV0" not in dump and TOKEN not in dump


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["self-hosted", "forge"], True),
        (["Self-Hosted", "Linux", "X64", "forge"], True),
        (["forge"], True),
        (["self-hosted"], False),
        (["ubuntu-latest"], False),
        (["self-hosted", "forge", "gpu"], False),
    ],
)
def test_labels(forge, labels, expected):
    forge.fake.add(1, labels)
    poll(forge)
    assert bool(grant(forge)) is expected


def test_public_repositories_and_forks_never_run(forge):
    forge.fake.add(1)
    forge.fake.fork = True
    poll(forge)
    assert grant(forge) is None
    forge.fake.fork = False
    forge.fake.add(2)
    poll(forge)
    # Made public between the poll and the claim.
    forge.fake.private = False
    assert grant(forge) is None and not forge.fake.runners
    assert poll(forge)[11] == "public_repository"
    with forge.app.state.engine.begin() as db:
        db.execute(text("DELETE FROM runners"))
        assert db.scalar(text("SELECT max(runnable) FROM actions_jobs")) == 0


def test_worker_access_pressure_and_pause(forge):
    forge.fake.add(1)
    poll(forge)
    assert post(forge, "/poll", READY, token="y" * 50).status_code == 401
    assert grant(forge, ready=False, reason="pressure") is None
    headers = login(forge)
    shared = forge.get("/api/v1/workers?project_id=11").json()
    assert shared[0]["id"] == "vps" and shared[0]["online"]
    assert forge.post("/api/v1/workers/vps/pause?project_id=11", headers=headers).is_success
    assert grant(forge) is None
    assert forge.post("/api/v1/workers/vps/resume?project_id=11", headers=headers).is_success
    assert grant(forge)


def test_idle_runner_is_stopped_but_busy_runner_is_not(forge):
    forge.fake.add(1)
    poll(forge)
    runner = grant(forge)
    base = f"/{runner['id']}"
    assert post(forge, base + "/heartbeat").is_success
    with forge.app.state.engine.begin() as db:
        db.execute(text("UPDATE runners SET started=started-200"))
    forge.fake.busy = True
    poll(forge)
    assert post(forge, base + "/heartbeat").json() == {"cancel": False}
    forge.fake.busy = False
    poll(forge)
    assert post(forge, base + "/heartbeat").json() == {"cancel": True}


def test_lost_worker_frees_the_slot(forge):
    forge.fake.add(1)
    poll(forge)
    runner = grant(forge)
    shift(forge, 200)
    assert post(forge, f"/{runner['id']}/heartbeat").status_code == 409
    poll(forge)
    assert forge.fake.deleted == [1]
    time.sleep(1.1)
    poll(forge)
    assert grant(forge)["id"] != runner["id"]


def test_failed_configuration_frees_the_slot(forge):
    forge.fake.add(1)
    poll(forge)
    forge.fake.fail = 500
    assert grant(forge) is None
    forge.fake.fail = 0
    shift(forge, 5)
    poll(forge)
    assert grant(forge)


def test_cancelled_job_leaves_the_queue(forge):
    forge.fake.add(1)
    poll(forge)
    del forge.fake.jobs[1]
    poll(forge)
    assert grant(forge) is None


def test_local_link(forge):
    app = forge.app
    link = login_link(app.state.engine, app.state.settings.github)
    assert forge.get(link).status_code == 403
    with TestClient(app, base_url="http://127.0.0.1:8421") as local:
        response = local.get(link, follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"] == "/runs"
        assert "HttpOnly" in response.headers["set-cookie"]
        assert "samesite=strict" in response.headers["set-cookie"].lower()
        assert "Max-Age=604800" in response.headers["set-cookie"]
        assert local.get(link).status_code == 403
        session = local.get("/api/v1/session").json()
        assert session["login"] == "owner"
        headers = {"X-CSRF-Token": session["csrf"], "Origin": "http://127.0.0.1:8421"}
        route = "/api/v1/workers/vps/pause?project_id=11"
        assert local.post(route, headers=headers).status_code == 404
        for bad in ("http://127.0.0.1:9999", "https://evil.test", "null"):
            assert local.post(route, headers=headers | {"Origin": bad}).status_code == 403
        token = local.cookies["forge-local"]
    # The same value is useless from any other origin or cookie name.
    for base, name in [
        ("http://127.0.0.1:9999", "forge-local"),
        ("https://ci.example.test", "forge-local"),
        ("https://ci.example.test", "__Host-forge"),
    ]:
        with TestClient(app, base_url=base, cookies={name: token}) as other:
            assert other.get("/api/v1/projects").status_code == 401


def test_dashboard_files(tmp_path):
    from fastapi import FastAPI
    from forge_ci.dashboard import install

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("home")
    (tmp_path / "assets/app.js").write_text("code")
    app = FastAPI()
    install(app, tmp_path)
    with TestClient(app) as api:
        assert api.get("/").text == api.get("/runs").text == "home"
        assert "immutable" in api.get("/assets/app.js").headers["cache-control"]
        assert "frame-ancestors 'none'" in api.get("/").headers["content-security-policy"]
        for path in (
            "/api/v1/missing",
            "/internal/x",
            "/assets/none.js",
            "/..%2f..%2fetc/passwd.x",
        ):
            assert api.get(path).status_code == 404


def test_actions_detail_scopes_steps_and_log_download(forge):
    forge.fake.add(1)
    poll(forge)
    login(forge)
    path = PROJECT + "/actions/1"
    assert forge.get(PROJECT + "/actions/2").status_code == 404
    raw = forge.fake.jobs[1]
    raw["steps"] = [dict(number=1, name="Unit tests", status="in_progress", conclusion=None)]
    data = forge.get(path).json()
    assert data["steps"][0]["name"] == "Unit tests"
    assert data["log_state"] == "pending"
    raw.update(status="completed", conclusion="success")
    provider = forge.app.state.actions_api

    def github(req):
        if req.url.host == "fixture.blob.core.windows.net":
            assert "authorization" not in req.headers and "cookie" not in req.headers
            return httpx.Response(200, content=b"Test output\nTOKEN=redact-me\n<script>\n")
        if req.url.path.endswith("/logs"):
            return httpx.Response(
                302, headers={"location": "https://fixture.blob.core.windows.net/log?sig=private"}
            )
        return forge.fake(req)

    with httpx.Client(transport=httpx.MockTransport(github)) as client:
        provider.http = client
        result = forge.get(path)
        assert result.status_code == 200 and result.json()["log_state"] == "available"
        assert "Test output" in result.text and "redact-me" not in result.text
        assert "sig=private" not in result.text
        raw["run_id"] = 99
        assert forge.get(path).status_code == 409
        forge.fake.private = False
        assert forge.get(path).status_code == 403


def test_unsafe_download_is_never_followed(forge):
    forge.fake.add(1)
    poll(forge)
    login(forge)
    raw = forge.fake.jobs[1]
    raw.update(status="completed", steps=[dict(number=1, name="check", status="completed")])

    def github(req):
        assert req.url.host == "api.github.com"
        if req.url.path.endswith("/steps/1/logs"):
            return httpx.Response(
                302, headers={"location": "https://wrong.invalid/log?token=secret"}
            )
        return forge.fake(req)

    with httpx.Client(transport=httpx.MockTransport(github)) as client:
        forge.app.state.actions_api.http = client
        assert forge.get(PROJECT + "/actions/1?step=2").status_code == 404
        result = forge.get(PROJECT + "/actions/1?step=1")
        assert result.json()["log_state"] == "unavailable"
        assert "secret" not in result.text


def test_multiple_workers_run_in_parallel_without_oversubscribing(client):
    token2 = "fixture-runner-" + "y" * 40
    cfg = client.app.state.settings
    cfg.actions = Actions(
        workers=[
            dict(id="vps-1", token_digest=hashlib.sha256(TOKEN.encode()).hexdigest()),
            dict(id="vps-2", token_digest=hashlib.sha256(token2.encode()).hexdigest()),
        ]
    )
    send(client)
    reconcile(client)
    fake = FakeGitHub()
    wakes = []
    with TestClient(create_app(cfg), base_url="https://ci.example.test") as api:
        with httpx.Client(transport=httpx.MockTransport(fake)) as http:
            api.app.state.actions_api = GitHubActions(http, lambda p: "app-jwt")
            api.app.state.wake_actions = wakes.append
            api.fake = fake
            # Only 1 queued job: second worker must not oversubscribe a wasted runner.
            fake.add(1)
            poll(api)
            first = post(api, "/poll", READY, token=TOKEN).json()["runner"]
            assert first is not None
            assert post(api, "/poll", READY, token=token2).json()["runner"] is None
            # Add a second queued job: second worker immediately takes a parallel runner.
            fake.add(2)
            poll(api)
            second = post(api, "/poll", READY, token=token2).json()["runner"]
            assert second is not None and second["id"] != first["id"]
            # Neither worker can take a second slot on itself.
            assert post(api, "/poll", READY, token=TOKEN).json()["runner"] is None
            # Finishing wakes the poller right after the next whole-second tick.
            done = post(api, f"/{first['id']}/finish", {"status": "succeeded"}, token=TOKEN)
            assert done.is_success
            assert wakes == [1.05]


def test_workflow_job_webhook_wakes_poller_only_for_valid_events(forge):
    wakes = []
    forge.app.state.wake_actions = wakes.append
    payload = dict(installation={"id": 1}, repository=REPO, action="queued")
    assert send(forge, payload, event="workflow_job").status_code == 204
    assert wakes == [0.0]
    assert send(forge, payload | {"action": "in_progress"}, event="workflow_job").status_code == 204
    assert wakes == [0.0]
    wrong_repo = payload | {"repository": dict(REPO, id=99)}
    assert send(forge, wrong_repo, event="workflow_job").status_code == 403
    assert wakes == [0.0]
    assert send(forge, payload, event="workflow_job", alter=b" ").status_code == 401
    assert wakes == [0.0]
