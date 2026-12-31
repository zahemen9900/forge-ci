"""One feed over every repository, which must show each person only their own."""

import json
import time

import pytest
from forge_ci.scheduler.config import Scheduler
from sqlalchemy import text
from test_actions import READY, forge, post  # noqa: F401
from test_github import SHA, login, send
from test_github import client as client

URL = "/api/v1/activity"
OWNER, VIEWER, OTHER, BOTH = 42, 43, 45, 46


def add(api, number, project=11, status="queued", **changes):
    """Save one mirrored job. `ago` moves its times into the past."""
    now = int(time.time()) - changes.pop("ago", 0)
    done = status == "completed"
    job = dict(
        id=number,
        project=project,
        run_id=number,
        workflow="CI",
        name=f"Job {number}",
        branch="main",
        sha=SHA,
        event="push",
        url=f"https://github.com/acme/x/actions/runs/{number}/job/{number}",
        status=status,
        conclusion="success" if done else None,
        runnable=1,
        runner=None,
        created=now - 60,
        started=None if status == "queued" else now - 50,
        completed=now if done else None,
        seen=now,
        pull=None,
    )
    with api.app.state.engine.begin() as db:
        db.execute(
            text("""INSERT INTO actions_jobs VALUES(:id,:project,:run_id,:workflow,:name,:branch,
            :sha,:event,:url,:status,:conclusion,:runnable,:runner,:created,:started,:completed,
            :seen,:pull)"""),
            job | changes,
        )


def run(api, sql, **params):
    with api.app.state.engine.begin() as db:
        db.execute(text(sql), params)


@pytest.fixture
def both(forge):  # noqa: F811
    """Two active repositories. Only one person can open both."""
    for p in forge.app.state.settings.github.projects:
        p.members[BOTH] = "viewer"
    run(
        forge,
        """INSERT INTO projects(id,installation,name,active) VALUES(12,2,'acme/two',1)
        ON CONFLICT(id) DO UPDATE SET active=1""",
    )
    return forge


def seen(api, **kwargs):
    answer = api.get(URL, **kwargs)
    assert answer.status_code == 200, answer.text
    return answer.json()


def ids(view):
    return {j["id"] for j in view["jobs"]}


def test_jobs_of_every_repository_are_listed_with_its_name(both):
    login(both, BOTH)
    run(
        both,
        """INSERT INTO runners(id,project,worker,status,started,expires,deadline)
        VALUES('abc',12,'vps','running',1,9999999999,9999999999)""",
    )
    add(both, 1)
    add(both, 2, 12, "in_progress", runner="forge-abc", pull=7)
    add(both, 3, 12, "completed", conclusion="failure")
    view = seen(both)
    found = {j["id"]: j for j in view["jobs"]}
    assert {k: (j["project_id"], j["project_name"]) for k, j in found.items()} == {
        1: (11, "acme/one"),
        2: (12, "acme/two"),
        3: (12, "acme/two"),
    }
    assert (found[2]["worker"], found[2]["pull"], found[2]["runnable"]) == ("vps", 7, True)
    assert view["summary"] == dict(running=1, queued=1, failed_24h=1)
    assert view["projects"] == [dict(id=11, name="acme/one"), dict(id=12, name="acme/two")]
    assert view["enabled"] is True and abs(view["now"] - time.time()) < 5


def test_each_person_sees_only_their_repositories(both):
    add(both, 1, 11, "in_progress")
    add(both, 2, 12, "in_progress", name="secret job", branch="secret-branch")
    for uid, project, job in ((OWNER, 11, 1), (VIEWER, 11, 1), (OTHER, 12, 2)):
        login(both, uid)
        view = seen(both)
        assert ids(view) == {job}
        assert [p["id"] for p in view["projects"]] == [project]
        assert view["summary"]["running"] == 1
        assert ("secret" in json.dumps(view)) is (project == 12)
        assert ("acme/two" in json.dumps(view)) is (project == 12)


def test_a_role_that_is_taken_away_ends_access_at_once(both):
    login(both, BOTH)
    add(both, 1)
    add(both, 2, 12)
    assert ids(seen(both)) == {1, 2}
    one, two = both.app.state.settings.github.projects
    del two.members[BOTH]
    assert ids(seen(both)) == {1}
    del one.members[BOTH]
    assert both.get(URL).status_code == 403


def test_a_key_sees_only_the_repository_it_was_made_for(both):
    both.app.state.settings.github.projects[1].members[OWNER] = "administrator"
    headers = login(both, OWNER)
    add(both, 1)
    add(both, 2, 12, "completed", conclusion="failure")
    assert ids(seen(both)) == {1, 2}
    path = "/api/v1/projects/11/credentials"
    key = both.post(path, headers=headers, json={"scope": "read"}).json()
    both.cookies.clear()
    auth = {"Authorization": "Bearer " + key["token"]}
    view = seen(both, headers=auth)
    assert ids(view) == {1}
    assert view["summary"] == dict(running=0, queued=1, failed_24h=0)
    assert "acme/two" not in json.dumps(view)


def test_strangers_are_refused(both):
    assert both.get(URL).status_code == 401
    bad = {"Authorization": "Bearer forge_" + "x" * 64}
    assert both.get(URL, headers=bad).status_code == 401


@pytest.mark.parametrize("change", ["active=0", "installation=99", "name='acme/old'"])
def test_repositories_that_are_not_active_are_left_out(both, change):
    login(both, BOTH)
    add(both, 1)
    add(both, 2, 12, "in_progress")
    run(both, f"UPDATE projects SET {change} WHERE id=12")
    view = seen(both)
    assert ids(view) == {1}
    assert view["summary"]["running"] == 0
    assert [p["id"] for p in view["projects"]] == [11]


def test_a_suspended_installation_leaves_the_feed(both):
    login(both, OWNER)
    add(both, 1)
    send(both, dict(installation={"id": 1}, action="suspend"), "installation")
    view = seen(both)
    assert (view["jobs"], view["projects"]) == ([], [])


def test_counts_cover_a_day_and_leave_out_jobs_that_cannot_run(both):
    login(both, BOTH)
    add(both, 1, status="completed", conclusion="failure", ago=86400 - 60)
    add(both, 2, status="completed", conclusion="failure", ago=86400 + 60)
    add(both, 3, status="completed", conclusion="timed_out")
    add(both, 4, status="completed", conclusion="cancelled")
    add(both, 5, runnable=0)
    add(both, 6)
    assert seen(both)["summary"] == dict(running=0, queued=1, failed_24h=2)


def test_runs_are_whole_and_a_job_that_just_ended_is_never_cut_off(both, monkeypatch):
    """The dashboard notices the end of a run here, even of one that took hours."""
    monkeypatch.setattr("forge_ci.actions.api.FEED", 2)
    login(both, BOTH)
    add(both, 1, status="completed", run_id=500, ago=9000)
    add(both, 2, status="completed", run_id=500, created=1)
    # The same run number in another repository is another run.
    add(both, 3, 12, "completed", run_id=500, ago=9000)
    for n in range(10, 14):
        add(both, n, status="completed", ago=100 * n)
    add(both, 20, 12, "in_progress", ago=8000)
    for n in range(21, 25):
        add(both, n, 12)
    assert ids(seen(both)) == {1, 2, 10, 20, 24}


def test_servers_say_whether_they_are_online_and_busy(both):
    login(both, OTHER)
    assert seen(both)["workers"] == []
    post(both, "/poll", READY)
    [worker] = seen(both)["workers"]
    assert (worker["id"], worker["online"], worker["busy"]) == ("vps", True, False)
    # Busy with a repository this person cannot open, which is not named.
    run(
        both,
        """INSERT INTO runners(id,project,worker,status,started,expires,deadline)
        VALUES('abc',11,'vps','running',1,9999999999,9999999999)""",
    )
    run(both, "UPDATE workers SET last_seen=last_seen-60")
    view = seen(both)
    assert (view["workers"][0]["online"], view["workers"][0]["busy"]) == (False, True)
    assert "acme/one" not in json.dumps(view)


def test_a_worker_of_one_repository_is_hidden_from_the_others(both):
    cfg = both.app.state.settings
    cfg.scheduler = Scheduler.model_construct(
        workers=[type("W", (), dict(id="private", project=11))()], projects=[]
    )
    run(
        both,
        "INSERT INTO workers(id,project,last_seen,info) VALUES('private',11,0,:info)",
        info=json.dumps(READY),
    )
    login(both, OTHER)
    assert seen(both)["workers"] == []
    login(both, OWNER)
    assert [w["id"] for w in seen(both)["workers"]] == ["private"]


def test_without_actions_the_feed_says_so(both):
    both.app.state.settings.actions = None
    login(both, BOTH)
    view = seen(both)
    assert (view["enabled"], view["jobs"], view["workers"]) == (False, [], [])
