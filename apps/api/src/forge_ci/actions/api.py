"""Worker endpoints for one-use runners and the dashboard's view of Actions jobs."""

import hashlib
import hmac
import json
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from forge_contracts.jobs import (
    Registration,
    RunnerGrant,
    RunnerPoll,
    RunnerResult,
    UsageReport,
)
from sqlalchemy import Connection, text

from forge_ci.github.auth import access, actor, config
from forge_ci.github.inbox import label, positive
from forge_ci.scheduler.api import servers
from forge_ci.scheduler.evidence import redact
from forge_ci.scheduler.state import Row, one, rows, transaction

from . import remote, state
from .config import Actions, ActionsWorker
from .provider import GitHubActions, when

router = APIRouter()
PREFIX = "/internal/v1/runners"
OK = {"ok": True}
# How many open and how many finished jobs choose the runs in the activity feed.
FEED = 200
DAY = 86400


def settings(req: Request) -> Actions:
    cfg: Actions | None = req.app.state.settings.actions
    if not cfg:
        raise HTTPException(503)
    return cfg


def identify(req: Request, db: Connection) -> ActionsWorker:
    headers = req.headers.getlist("authorization")
    if len(headers) != 1 or not headers[0].startswith("Bearer ") or len(headers[0]) < 39:
        raise HTTPException(401)
    digest = hashlib.sha256(headers[0][7:].encode()).hexdigest()
    for w in settings(req).workers:
        if hmac.compare_digest(w.token_digest, digest):
            return w
    if found := remote.find(db, digest):
        return found
    raise HTTPException(401)


@router.post(PREFIX + "/boot")
def boot(request: Request) -> dict[str, bool]:
    """Close any runner rows orphaned by a previous process of this serial worker."""
    engine = request.app.state.engine
    with engine.connect() as db:
        identify(request, db)
    with transaction(engine) as db:
        w = identify(request, db)
        now = int(time.time())
        orphaned = db.execute(
            text("""UPDATE runners SET status='infrastructure_error',ended=:now
            WHERE worker=:id AND ended IS NULL"""),
            dict(id=w.id, now=now),
        ).rowcount
    if orphaned:
        request.app.state.wake_actions(1.05)
    return OK


@router.post(PREFIX + "/poll")
def poll(request: Request, body: Registration) -> RunnerPoll:
    engine = request.app.state.engine
    # Read only, so a wrong token never waits for or takes the write lock.
    with engine.connect() as db:
        identify(request, db)
    with transaction(engine) as db:
        # Again, because the worker may have been removed since.
        w = identify(request, db)
        # Project zero marks a worker shared by every repository.
        db.execute(
            text("""INSERT INTO workers(id,project,last_seen,info) VALUES(:id,0,:now,:info)
            ON CONFLICT(id) DO UPDATE SET last_seen=:now,info=:info WHERE project=0"""),
            dict(id=w.id, now=int(time.time()), info=body.model_dump_json()),
        )
        mode = one(db, "SELECT mode FROM workers WHERE id=:id AND project=0", id=w.id)["mode"]
    api = request.app.state.actions_api
    if mode != "active" or not body.ready or not api:
        return RunnerPoll(mode=mode)
    github, cfg = config(request), settings(request)
    slot = state.reserve(engine, github, cfg, w.id)
    if not slot:
        return RunnerPoll(mode=mode)
    project = next(p for p in github.projects if p.id == slot["project"])
    try:
        # Recheck here because visibility can change after the last poll.
        if not api.private(project):
            raise state.SyncFailure("public_repository")
        gid, secret = api.create_runner(project, "forge-" + slot["id"], cfg.labels)
        grant = RunnerGrant(id=slot["id"], project=project.id, timeout=cfg.timeout, config=secret)
    except state.FAILURES:
        with transaction(engine) as db:
            state.finish(db, slot["id"], "infrastructure_error")
        return RunnerPoll(mode=mode)
    with transaction(engine) as db:
        db.execute(text("UPDATE runners SET github_id=:g WHERE id=:id"), dict(g=gid, id=slot["id"]))
    return RunnerPoll(mode=mode, runner=grant)


def owned(req: Request, db: Connection, rid: str) -> Row:
    w = identify(req, db)
    row = one(db, "SELECT * FROM runners WHERE id=:id AND worker=:w", id=rid, w=w.id)
    if row["ended"] is not None or row["expires"] <= time.time():
        raise HTTPException(409)
    return row


@router.post(PREFIX + "/{rid}/heartbeat")
def heartbeat(request: Request, rid: str) -> dict[str, bool]:
    now = int(time.time())
    with transaction(request.app.state.engine) as db:
        row = owned(request, db, rid)
        db.execute(
            text("""UPDATE runners SET status='running',expires=min(deadline,:e)
            WHERE id=:id"""),
            dict(e=now + state.LEASE, id=rid),
        )
        db.execute(
            text("UPDATE workers SET last_seen=:now WHERE id=:w"), dict(now=now, w=row["worker"])
        )
        return {"cancel": bool(row["stop"])}


@router.post(PREFIX + "/{rid}/finish")
def finish(request: Request, rid: str, body: RunnerResult) -> dict[str, bool]:
    with transaction(request.app.state.engine) as db:
        owned(request, db, rid)
        state.finish(db, rid, body.status)
    # Wake the poller just after the next whole-second tick so seen > max(ended) passes
    # immediately for the next queued job instead of waiting a full 10-second poll cycle.
    request.app.state.wake_actions(1.05)
    return OK


@router.post(PREFIX + "/usage")
def usage(request: Request, body: UsageReport) -> dict[str, bool]:
    with request.app.state.engine.connect() as db:
        identify(request, db)
    known = {p.id for p in config(request).projects}
    with transaction(request.app.state.engine) as db:
        # Again, because the worker may have been removed since.
        w = identify(request, db)
        if body.caches is not None:
            db.execute(
                text("UPDATE workers SET measured=:now WHERE id=:w AND project=0"),
                dict(now=int(time.time()), w=w.id),
            )
            db.execute(text("DELETE FROM cache_usage WHERE worker=:w"), dict(w=w.id))
            for c in body.caches:
                if c.project in known:
                    db.execute(
                        text("INSERT OR REPLACE INTO cache_usage VALUES(:w,:p,:s)"),
                        dict(w=w.id, p=c.project, s=c.size),
                    )
        for r in body.runners:
            db.execute(
                text("UPDATE runners SET received=:r,sent=:s WHERE id=:id AND worker=:w"),
                dict(r=r.received, s=r.sent, id=r.id, w=w.id),
            )
    return OK


@router.get("/api/v1/projects/{project_id}/actions")
def jobs(request: Request, project_id: int, run: int | None = None) -> Row:
    """The runs of the newest jobs, or one run that may be older. Runs are always whole."""
    if run is not None and not 0 < run < 2**63:
        raise HTTPException(404)
    with request.app.state.engine.connect() as db:
        _, p = access(request, db, project_id)
        cfg: Actions | None = request.app.state.settings.actions
        found = rows(
            db,
            """SELECT j.id,run_id,workflow,name,branch,sha,event,url,j.status,conclusion,runnable,
            created,j.started,completed,pull,worker FROM actions_jobs j
            LEFT JOIN runners ON runners.id=substr(runner,7) AND runner LIKE 'forge-%'
            WHERE j.project=:p AND run_id IN (SELECT run_id FROM (SELECT run_id FROM actions_jobs
            WHERE project=:p AND (:run IS NULL OR run_id=:run)
            ORDER BY created DESC,id DESC LIMIT 100)) ORDER BY created DESC,j.id DESC""",
            p=p.id,
            run=run,
        )
    for job in found:
        job["runnable"] = bool(job["runnable"])
    return dict(
        enabled=cfg is not None,
        runs_on=["self-hosted", cfg.label] if cfg else [],
        failure=request.app.state.actions_failures.get(p.id),
        jobs=found,
    )


@router.get("/api/v1/activity")
def activity(request: Request) -> Row:
    """Recent jobs of every active repository this person or key can open."""
    now = int(time.time())
    with request.app.state.engine.connect() as db:
        who = actor(request, db)
        active = {
            (r["id"], r["installation"], r["name"])
            for r in rows(db, "SELECT id,installation,name FROM projects WHERE active=1")
        }
        # Every query below reads only these.
        mine = {
            p.id: p.name
            for p in config(request).projects
            if who.role(p) and (p.id, p.installation, p.name) in active
        }
        ids = json.dumps(list(mine))
        # Finished jobs are chosen by when they ended, so the end of a long run is never missed.
        found = rows(
            db,
            """WITH mine AS (SELECT * FROM actions_jobs
              WHERE project IN (SELECT value FROM json_each(:ids))),
            chosen AS (SELECT project,run_id FROM (SELECT project,run_id FROM mine
              WHERE status!='completed'
              ORDER BY status='in_progress' DESC,created DESC,id DESC LIMIT :feed)
            UNION SELECT project,run_id FROM (SELECT project,run_id FROM mine
              WHERE status='completed'
              ORDER BY coalesce(completed,created) DESC,id DESC LIMIT :feed))
            SELECT j.id,j.project AS project_id,j.run_id,workflow,name,branch,sha,event,url,
            j.status,conclusion,runnable,created,j.started,completed,pull,worker
            FROM mine j JOIN chosen c ON c.project=j.project AND c.run_id=j.run_id
            LEFT JOIN runners ON runners.id=substr(runner,7) AND runner LIKE 'forge-%'
            ORDER BY created DESC,j.id DESC""",
            ids=ids,
            feed=FEED,
        )
        summary = one(
            db,
            """SELECT count(*) FILTER (WHERE status='in_progress') AS running,
            count(*) FILTER (WHERE status NOT IN ('in_progress','completed') AND runnable=1)
              AS queued,
            count(*) FILTER (WHERE status='completed' AND conclusion IN ('failure','timed_out')
              AND completed>=:since) AS failed_24h
            FROM actions_jobs WHERE project IN (SELECT value FROM json_each(:ids))""",
            ids=ids,
            since=now - DAY,
        )
        # A shared server can be busy for someone else. Say only that, never with what.
        busy = {
            r["worker"]
            for r in rows(
                db,
                """SELECT worker FROM runners WHERE ended IS NULL
                UNION SELECT worker FROM attempts WHERE ended IS NULL""",
            )
        }
        workers = [dict(w, busy=w["id"] in busy) for w in servers(request, db, set(mine))]
    for job in found:
        job.update(project_name=mine[job["project_id"]], runnable=bool(job["runnable"]))
    return dict(
        now=now,
        enabled=request.app.state.settings.actions is not None,
        projects=[dict(id=k, name=v) for k, v in mine.items()],
        summary=summary,
        workers=workers,
        jobs=found,
    )


@router.get("/api/v1/projects/{project_id}/actions/{job_id}")
def detail(request: Request, project_id: int, job_id: int, step: int | None = None) -> Row:
    """The browser selects a mirrored job, never a URL or an installation."""
    with request.app.state.engine.connect() as db:
        who, p = access(request, db, project_id)
        if who.scope:
            raise HTTPException(403)
        if not 0 < job_id < 2**63:
            raise HTTPException(404)
        saved = one(
            db, "SELECT run_id,sha FROM actions_jobs WHERE project=:p AND id=:j", p=p.id, j=job_id
        )
    api: GitHubActions | None = request.app.state.actions_api
    if not api:
        raise HTTPException(503)
    try:
        if not api.private(p):
            raise HTTPException(403)
        raw = api.get(p, f"/actions/jobs/{job_id}")
        if (raw["id"], raw["run_id"], raw["head_sha"]) != (job_id, saved["run_id"], saved["sha"]):
            raise HTTPException(409)
        steps = [
            dict(
                number=positive(item["number"]),
                name=label(item["name"]),
                status=label(item["status"]),
                conclusion=item.get("conclusion"),
                started=when(item.get("started_at")),
                completed=when(item.get("completed_at")),
            )
            for item in raw.get("steps", [])
        ]
        if step is not None and not any(s["number"] == step for s in steps):
            raise HTTPException(404)
        result: Row = dict(
            steps=steps,
            runner=raw.get("runner_name"),
            labels=raw.get("labels", []),
            log_state="pending",
            logs="",
            truncated=False,
        )
    except state.FAILURES:
        raise HTTPException(502) from None
    if raw["status"] in ("in_progress", "completed"):
        try:
            logs, truncated = api.logs(p, job_id, step)
            result.update(log_state="available", logs=redact(logs), truncated=truncated)
        except (*state.FAILURES, httpx.InvalidURL):
            if raw["status"] == "completed":
                result["log_state"] = "unavailable"
    return result
