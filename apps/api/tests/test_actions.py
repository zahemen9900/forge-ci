import hashlib
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from forge_ci.actions import provider, state
from forge_ci.actions.config import Actions
from forge_ci.actions.provider import PERMISSIONS, GitHubActions
from forge_ci.github.auth import login_link
from forge_ci.github.provider import SyncFailure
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
        self.owner = 77
        self.requests = []
        self.pushed = {}
        self.pulls = []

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
            if body == {"permissions": {"metadata": "read"}}:
                return httpx.Response(201, json=dict(token="m", expires_at="2036-01-01T00:00:00Z"))
            assert body == {
                "repository_ids": [11 if "/1/" in path else 12],
                "permissions": PERMISSIONS,
            }
            if "/2/" in path:
                return httpx.Response(404)
            return httpx.Response(201, json=dict(token="t", expires_at="2036-01-01T00:00:00Z"))
        if path == "/installation/repositories":
            assert req.headers["authorization"] == "Bearer m"
            start = 100 * int(req.url.params["page"]) - 100
            repos = [dict(id=k, pushed_at=v) for k, v in self.pushed.items()]
            return httpx.Response(200, json=dict(repositories=repos[start : start + 100]))
        assert req.headers["authorization"] == "Bearer t"
        if self.fail:
            return httpx.Response(self.fail)
        path = path.removeprefix("/repos/acme/one")
        if path == "":
            tag = f"{self.private}-{self.owner}"
            if req.headers.get("if-none-match") == tag:
                return httpx.Response(304)
            body = dict(REPO, private=self.private, owner={"id": self.owner})
            return httpx.Response(200, json=body, headers={"ETag": tag})
        if path == "/actions/runs":
            jobs = [j for j in self.jobs.values() if j["status"] == req.url.params["status"]]
            head = {"id": 99 if self.fork else 11}
            pulls = [dict(number=n, base={"repo": {"id": r}}) for n, r in self.pulls]
            run = dict(id=100, event="push", head_repository=head, pull_requests=pulls)
            runs = [run] if jobs else []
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


@pytest.fixture
def many(forge, monkeypatch):
    """Run cycles over 200 repositories and return what each one read."""
    app = forge.app.state
    api = app.actions_api
    first = app.settings.github.projects[0]
    extra = [first.model_copy(update=dict(id=n, name=f"acme/r{n}")) for n in range(1000, 1198)]
    github = app.settings.github.model_copy(
        update=dict(projects=[*app.settings.github.projects, *extra])
    )
    reads = []
    monkeypatch.setattr(state, "refresh", lambda engine, cfg, api, p: reads.append(p.id))

    def cycle():
        reads.clear()
        state.poll(app.engine, github, app.settings.actions, api)
        return list(reads)

    return cycle


def ago(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))


def test_quiet_repositories_take_turns(many):
    cycles = [many() for _ in range(40)]
    assert {len(c) for c in cycles} == {state.BATCH}
    assert len({p for c in cycles for p in c}) == 200


def test_a_push_is_noticed_at_once(forge, many):
    forge.fake.pushed = {n: ago(86400) for n in range(1000, 1198)}
    many()
    # It is on the second page of GitHub's list.
    forge.fake.pushed[1197] = ago(5)
    assert many()[0] == 1197
    assert many()[0] == 1197
    forge.fake.pushed[1197] = ago(state.RECENT + 5)
    assert 1197 not in many()


def test_many_pushes_take_turns(forge, many):
    pushed = set(range(1000, 1012))
    forge.fake.pushed = {n: ago(5) for n in pushed}
    assert pushed <= {p for _ in range(3) for p in many()[: state.BATCH]}


def test_newest_pushes_are_read_first_after_a_restart(forge, many):
    forge.fake.pushed = {n: ago(90000 - n) for n in range(1000, 1198)}
    assert many() == [1197, 1196, 1195, 1194, 1193]


def test_repositories_that_used_forge_do_not_wait_for_the_rest(forge, many):
    engine, cfg = forge.app.state.engine, forge.app.state.settings.actions
    job = dict(id=1, project=11, run_id=1, workflow="Tests", name="Job", branch="main", sha=SHA)
    job |= dict(
        event="push",
        url="",
        conclusion=None,
        labels=["forge"],
        trusted=True,
        runner=None,
        pull=None,
    )
    job |= dict(created=1, started=None, completed=None)
    for status in ("queued", "completed"):
        with state.transaction(engine) as db:
            state.save(db, cfg, job | dict(status=status), int(time.time()))
        for _ in range(3):
            read = many()
            assert read[0] == 11 and len(read) == 1 + state.BATCH


def test_a_failed_listing_is_paused_and_every_repository_still_gets_a_turn(forge, many):
    forge.fake.pushed = {1000: "not a date"}
    cycles = [many() for _ in range(40)]
    assert len({p for c in cycles for p in c}) == 200
    lists = [p for _, p, _ in forge.fake.requests if p == "/installation/repositories"]
    assert len(lists) == 2  # One for each installation.


def test_one_rate_limit_does_not_slow_every_later_cycle(forge, many, monkeypatch):
    """Its repository waits for its turn again, but the others must not wait for it."""
    app = forge.app.state
    github = app.settings.github
    monkeypatch.setattr(state, "resync", lambda *args: None)
    answers = iter([SyncFailure("rate_limited")])

    def refresh(engine, cfg, api, p):
        if failure := next(answers, None):
            raise failure

    monkeypatch.setattr(state, "refresh", refresh)
    first = github.projects[0]
    extra = [first.model_copy(update=dict(id=n, name=f"acme/r{n}")) for n in range(1000, 1198)]
    busy = github.model_copy(update=dict(projects=[*github.projects, *extra]))
    delays = [
        state.watch(app.engine, busy, app.settings.actions, app.actions_api)[0] for _ in range(4)
    ]
    assert delays == [120, 10, 10, 10]


def test_repositories_with_jobs_are_read_before_the_listing(forge, monkeypatch):
    """A slow listing must not make a waiting job look out of date."""
    monkeypatch.setattr(state, "BATCH", 1)
    forge.fake.add(1)
    poll(forge)
    forge.fake.requests.clear()
    poll(forge)
    paths = [path for _, path, _ in forge.fake.requests]
    assert paths.index("/repos/acme/one") < paths.index("/installation/repositories")


def test_few_repositories_are_all_read_without_a_listing(forge):
    poll(forge)
    poll(forge)
    assert set(forge.app.state.actions_api.polled) == {11, 12}
    assert not [p for _, p, _ in forge.fake.requests if p == "/installation/repositories"]


def test_answers_read_often_stay_cached(monkeypatch):
    monkeypatch.setattr(provider, "CACHED", 3)
    full = []

    def github(req):
        if req.headers.get("if-none-match") == "tag":
            return httpx.Response(304)
        full.append(req.url.path)
        return httpx.Response(200, json=req.url.path, headers={"ETag": "tag"})

    with httpx.Client(transport=httpx.MockTransport(github)) as http:
        api = GitHubActions(http, lambda p: "jwt")
        for n in range(20):
            assert api.read("one", "t", "/busy") == "/busy"
            assert api.read("one", "t", f"/quiet/{n}") == f"/quiet/{n}"
        # Another account must never get this account's answer.
        api.read("two", "t", "/busy")
    assert full.count("/busy") == 2
    assert len(api.cache) == 3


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
    # Older workers say "pressure" for each of the others.
    for reason in ("memory", "disk", "busy", "pressure"):
        assert grant(forge, ready=False, reason=reason) is None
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


def test_a_repository_that_changed_owner_gets_no_runner(forge):
    """The account is checked again before each job, not only when it is enabled."""
    project = forge.app.state.settings.github.projects[0]
    forge.fake.add(1)
    poll(forge)
    project.account = 77
    forge.fake.owner = 66
    assert grant(forge) is None
    assert not forge.fake.runners
    assert poll(forge)[11] == "access_denied"
    forge.fake.owner = 77
    # A repository needs a poll that is newer than its last runner.
    with forge.app.state.engine.begin() as db:
        db.execute(text("UPDATE runners SET ended=ended-5"))
    poll(forge)
    assert grant(forge)


def storage(api, project=11):
    response = api.get("/api/v1/storage", params=dict(project_id=project))
    assert response.is_success
    return response.json()


def test_storage_shows_what_workers_measured(forge):
    """Actions jobs keep nothing in the native evidence tables, so this was always 0 B."""
    login(forge)
    grant(forge)
    # A worker that has not measured, or an older one that cannot, is not the same as zero.
    assert storage(forge) == dict(
        logs=0,
        artifacts=0,
        cache=None,
        unmeasured=1,
        network=None,
        workers={"vps": dict(cache=None, network=None)},
    )
    # Project 99 is not configured.
    caches = [dict(project=11, size=5 << 30), dict(project=99, size=7)]
    assert post(forge, "/usage", dict(caches=caches)).json() == {"ok": True}
    assert storage(forge)["cache"] == 5 << 30 and storage(forge)["unmeasured"] == 0
    with forge.app.state.engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM cache_usage")) == 1
    # A report without sizes changes nothing. One without this repository means it was evicted.
    assert post(forge, "/usage", {}).is_success
    assert storage(forge)["cache"] == 5 << 30
    assert post(forge, "/usage", dict(caches=[])).is_success
    assert storage(forge)["cache"] == 0


def test_storage_survives_an_api_restart(forge):
    post(forge, "/poll", READY)
    post(forge, "/usage", dict(caches=[dict(project=11, size=4096)]))
    with TestClient(
        create_app(forge.app.state.settings), base_url="https://ci.example.test"
    ) as api:
        login(api)
        assert storage(api)["cache"] == 4096


def test_storage_adds_up_every_configured_worker(forge):
    token2 = "fixture-runner-" + "y" * 40
    actions = forge.app.state.settings.actions
    second = dict(id="vps-2", token_digest=hashlib.sha256(token2.encode()).hexdigest())
    both = Actions(workers=[*(w.model_dump() for w in actions.workers), second])
    forge.app.state.settings.actions = both
    login(forge)
    for token in (TOKEN, token2):
        post(forge, "/poll", READY, token)
    post(forge, "/usage", dict(caches=[dict(project=11, size=100)]))
    assert (storage(forge)["cache"], storage(forge)["unmeasured"]) == (100, 1)
    post(forge, "/usage", dict(caches=[dict(project=11, size=20)]), token2)
    assert (storage(forge)["cache"], storage(forge)["unmeasured"]) == (120, 0)
    each = {w: v["cache"] for w, v in storage(forge)["workers"].items()}
    assert sorted(each.values()) == [20, 100]
    # A removed worker no longer counts.
    forge.app.state.settings.actions = actions
    assert storage(forge)["cache"] == 100


def test_network_use_is_kept_for_thirty_days(forge):
    login(forge)
    forge.fake.add(1)
    poll(forge)
    rid = grant(forge)["id"]
    post(forge, f"/{rid}/finish", {"status": "succeeded"})
    used = dict(runners=[dict(id=rid, received=3000, sent=200)])
    # A report can arrive after the job, and more than once.
    assert post(forge, "/usage", used).is_success and post(forge, "/usage", used).is_success
    network = storage(forge)["network"]
    assert (network["received"], network["sent"]) == (3000, 200)
    assert abs(network["since"] - time.time()) < 60
    shift(forge, state.KEEP + 60)
    assert storage(forge)["network"] is None


def test_a_worker_cannot_report_nonsense_or_for_another_worker(forge):
    login(forge)
    forge.fake.add(1)
    poll(forge)
    rid = grant(forge)["id"]
    with forge.app.state.engine.begin() as db:
        db.execute(text("UPDATE runners SET worker='other'"))
    assert post(forge, "/usage", dict(runners=[dict(id=rid, received=1, sent=1)])).is_success
    assert storage(forge)["network"] is None
    for size in (-1, 1 << 48, "x", None):
        assert post(forge, "/usage", dict(caches=[dict(project=11, size=size)])).status_code == 422
        entry = dict(id=rid, received=size, sent=0)
        assert post(forge, "/usage", dict(runners=[entry])).status_code == 422
    assert post(forge, "/usage", {}, token="x" * 40).status_code == 401


def test_worker_boot_clears_orphaned_runner_and_wakes_poller(forge):
    forge.fake.add(1)
    poll(forge)
    first = grant(forge)
    assert first is not None
    # Simulate an interrupted worker whose /finish never reached the API before restart.
    wakes: list[float] = []
    forge.app.state.wake_actions = lambda delay=0.0: wakes.append(delay)
    # Another worker's active runner must stay untouched.
    with forge.app.state.engine.begin() as db:
        db.execute(
            text("""INSERT INTO runners(id,project,worker,status,started,expires,deadline)
            VALUES('other111111111111111111111111111',11,'remote','running',:now,:exp,:exp)"""),
            dict(now=int(time.time()), exp=int(time.time()) + 300),
        )
    # A duplicate /poll must still stay fenced while the lease is open.
    assert grant(forge) is None and wakes == []
    # When the worker restarts and calls /boot, its own orphaned row closes immediately.
    assert post(forge, "/boot", {}).is_success
    assert wakes == [1.05]
    with forge.app.state.engine.connect() as db:
        mine = (
            db.execute(text("SELECT status,ended FROM runners WHERE id=:id"), dict(id=first["id"]))
            .mappings()
            .one()
        )
        other = (
            db.execute(
                text("SELECT status,ended FROM runners WHERE id='other111111111111111111111111111'")
            )
            .mappings()
            .one()
        )
    assert mine["status"] == "infrastructure_error" and mine["ended"] is not None
    assert other["status"] == "running" and other["ended"] is None
    # Once the woke poller refreshes GitHub (seen > ended), the worker immediately picks up work.
    forge.fake.add(2)
    with forge.app.state.engine.begin() as db:
        db.execute(text("UPDATE runners SET ended=ended-5 WHERE id=:id"), dict(id=first["id"]))
    poll(forge)
    second = grant(forge)
    assert second is not None and second["id"] != first["id"]


def test_a_job_keeps_its_pull_request_and_server(forge):
    login(forge)
    fake = forge.fake
    # The second repository only shares the same commits.
    fake.pulls = [(3, 99), (7, 11)]
    fake.add(1)
    poll(forge)
    rid = grant(forge)["id"]
    # GitHub drops the number once the pull request is closed.
    fake.pulls = []
    fake.add(1, status="in_progress", runner_name="forge-" + rid)
    poll(forge)
    done = dict(status="completed", completed_at="2026-12-27T00:01:00Z")
    fake.add(1, **done, conclusion="failure", runner_name="forge-" + rid)
    poll(forge)
    [job] = forge.get(PROJECT + "/actions").json()["jobs"]
    assert (job["pull"], job["worker"]) == (7, "vps")
    [pull] = forge.get(PROJECT + "/pulls").json()
    [run] = pull["runs"]
    assert (run["id"], run["workflow"]) == (100, "Tests")
    assert run["states"] == [dict(status="completed", conclusion="failure", runnable=True)]
    assert run["completed"] - run["created"] == 59


def test_pull_requests_list_the_closed_ones_that_ran_here(forge):
    login(forge)
    with forge.app.state.engine.begin() as db:
        for number, ended in ((8, "closed"), (9, "closed"), (10, "open")):
            db.execute(
                text("""INSERT INTO pulls VALUES(11,:n,'Title','alice',:state,0,:sha,:sha,
                'topic',0,NULL,NULL)"""),
                dict(n=number, state=ended, sha=SHA),
            )
        # A rerun replaced job 1 of run 500. Run 501 still has an open job.
        for job, run, name, conclusion, created, completed in (
            (1, 500, "Test", "failure", 100, 110),
            (2, 500, "Lint", "success", 100, 105),
            (3, 500, "Test", "success", 200, 230),
            (4, 501, "Test", "success", 300, 310),
            (5, 501, "Lint", None, 300, None),
        ):
            db.execute(
                text("""INSERT INTO actions_jobs VALUES(:id,11,:run,'CI',:name,'topic',:sha,
                'pull_request','','x',:c,1,NULL,:created,:created,:completed,0,8)"""),
                dict(id=job, run=run, name=name, c=conclusion, created=created, sha=SHA)
                | dict(completed=completed),
            )

    def numbers(query=""):
        return [p["number"] for p in forge.get(PROJECT + "/pulls" + query).json()]

    # Closed ones are new, so earlier clients keep getting only the open ones.
    assert numbers() == numbers("?state=open") == [10, 7]
    assert numbers("?state=closed") == [8]
    assert numbers("?state=all") == [10, 8, 7]
    assert numbers("?state=all&limit=1&offset=1") == [8]
    assert forge.get(PROJECT + "/pulls?state=merged").status_code == 422
    [pull] = forge.get(PROJECT + "/pulls?state=closed").json()
    newer, older = pull["runs"]
    assert (newer["id"], newer["completed"], len(newer["states"])) == (501, None, 2)
    assert (older["id"], older["created"], older["completed"]) == (500, 100, 230)
    assert [s["conclusion"] for s in older["states"]] == ["success"]
    # One run can be opened after it left the list of newest jobs.
    jobs = forge.get(PROJECT + "/actions?run=501").json()["jobs"]
    assert {j["id"] for j in jobs} == {4, 5}
    assert forge.get(PROJECT + "/actions?run=0").status_code == 404


def test_runs_are_never_listed_in_part(forge):
    login(forge)
    with forge.app.state.engine.begin() as db:
        # Run 600 has more jobs than the limit, and its oldest one failed.
        for job in range(1, 131):
            run = 500 if job <= 5 else 600
            db.execute(
                text("""INSERT INTO actions_jobs VALUES(:id,11,:run,'CI',:name,'topic',:sha,
                'push','','completed',:c,1,NULL,:id,:id,:id,0,NULL)"""),
                dict(id=job, run=run, name=f"Job {job}", sha=SHA)
                | dict(c="failure" if job == 6 else "success"),
            )
    for query in ("", "?run=600"):
        jobs = forge.get(PROJECT + "/actions" + query).json()["jobs"]
        assert [j["id"] for j in jobs] == list(range(130, 5, -1))
        assert jobs[-1]["conclusion"] == "failure"
