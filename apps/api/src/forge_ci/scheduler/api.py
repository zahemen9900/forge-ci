import hashlib
import json
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from forge_contracts.jobs import Approval, Job, JobView, Registration, RunView, Trigger
from sqlalchemy import Connection, text

from forge_ci.actions import remote
from forge_ci.github.auth import Actor, access, audit
from forge_ci.github.settings import Project

from .state import (
    OPEN,
    Row,
    cancel,
    catalog,
    current,
    enqueue,
    one,
    recover,
    refresh,
    rows,
    settings,
    target_of,
    transaction,
)

router = APIRouter(prefix="/api/v1")


def authorized(
    req: Request, db: Connection, rid: str, permission: str = "read"
) -> tuple[Row, Actor, Project]:
    run = one(db, "SELECT * FROM runs WHERE id=:id", id=rid)
    who, p = access(req, db, run["project"], permission)
    if (run["installation"], run["repo"]) != (p.installation, p.name):
        raise HTTPException(404)
    if who.scope and permission != "read":
        raise HTTPException(403)
    return run, who, p


def view(db: Connection, rid: str) -> RunView:
    run = one(db, "SELECT * FROM runs WHERE id=:id", id=rid)
    jobs = []
    for j in rows(db, "SELECT * FROM jobs WHERE run_id=:id ORDER BY rowid", id=rid):
        spec = Job.model_validate_json(j["spec"])
        needs = rows(
            db,
            """SELECT spec FROM dependencies JOIN jobs ON prerequisite=jobs.id
           WHERE job=:j ORDER BY jobs.rowid""",
            j=j["id"],
        )
        attempts = rows(
            db,
            """SELECT id,status,worker,started,ended,steps FROM attempts
              WHERE job=:j ORDER BY rowid""",
            j=j["id"],
        )
        for a in attempts:
            a["steps"] = json.loads(a["steps"])
        jobs.append(
            dict(
                id=j["id"],
                name=spec.name,
                status=j["status"],
                cpu=spec.cpu,
                memory_mb=spec.memory_mb,
                needs=[json.loads(n["spec"])["name"] for n in needs],
                attempts=attempts,
            )
        )
    return RunView(
        **target_of(run).model_dump(),
        id=rid,
        project_id=run["project"],
        created=run["created"],
        status=run["status"],
        jobs=[JobView.model_validate(j) for j in jobs],
    )


@router.get("/projects/{project_id}/pipelines")
def pipelines(request: Request, project_id: int) -> list[Row]:
    with request.app.state.engine.connect() as db:
        _, p = access(request, db, project_id)
        if not request.app.state.settings.scheduler:
            return []
        return [
            dict(id=x.id, name=x.name, digest=x.digest)
            for x in catalog(settings(request), p).pipelines
            if "manual" in x.triggers
        ]


@router.get("/projects/{project_id}/runs")
def runs(request: Request, project_id: int) -> list[RunView]:
    with request.app.state.engine.connect() as db:
        _, p = access(request, db, project_id)
        return [
            view(db, r["id"])
            for r in rows(
                db,
                """SELECT id FROM runs WHERE
            project=:p AND installation=:i AND repo=:n ORDER BY rowid DESC LIMIT 50""",
                p=p.id,
                i=p.installation,
                n=p.name,
            )
        ]


def key(request: Request, uid: int) -> str | None:
    value = request.headers.get("Idempotency-Key")
    if value is None:
        return None
    if not 1 <= len(value) <= 128:
        raise HTTPException(422)
    return hashlib.sha256(f"{uid}/{request.url.path}/{value}".encode()).hexdigest()


@router.post("/projects/{project_id}/runs")
def create(request: Request, project_id: int, body: Trigger) -> RunView:
    with transaction(request.app.state.engine) as db:
        who, p = access(request, db, project_id, "sync")
        if who.scope:
            raise HTTPException(403)
        rid = enqueue(db, settings(request), p, body, key(request, who.uid))
        audit(db, who.uid, "run.create", p.id, rid)
        return view(db, rid)


@router.get("/runs/{rid}")
def detail(request: Request, rid: str) -> RunView:
    with request.app.state.engine.connect() as db:
        authorized(request, db, rid)
        return view(db, rid)


@router.post("/runs/{rid}/approve")
def approve(request: Request, rid: str, body: Approval) -> RunView:
    with transaction(request.app.state.engine) as db:
        run, who, p = authorized(request, db, rid, "admin")
        if run["status"] != "blocked" or any(run[k] != v for k, v in body.model_dump().items()):
            raise HTTPException(409)
        current(db, settings(request), p, run)
        refresh(db, rid)
        audit(db, who.uid, "run.approve", p.id, rid)
        return view(db, rid)


@router.post("/runs/{rid}/{action}")
def mutate(request: Request, rid: str, action: Literal["cancel", "retry"]) -> RunView:
    with transaction(request.app.state.engine) as db:
        recover(db)
        run, who, p = authorized(request, db, rid, "sync")
        if action == "cancel":
            if run["status"] not in OPEN:
                raise HTTPException(409)
            cancel(db, rid)
        else:
            if run["status"] in OPEN:
                raise HTTPException(409)
            current(db, settings(request), p, run)
            rid = enqueue(db, settings(request), p, target_of(run), key(request, who.uid))
        audit(db, who.uid, "run." + action, p.id, rid)
        return view(db, rid)


@router.get("/workers")
def workers(request: Request, project_id: int) -> list[Row]:
    with request.app.state.engine.connect() as db:
        access(request, db, project_id)
        cfg = request.app.state.settings
        ids = (
            {w.id for w in cfg.scheduler.workers if w.project == project_id}
            if cfg.scheduler
            else set()
        )
        extra: set[str] = set()
        if cfg.actions:
            extra = remote.names(db)
            ids |= {w.id for w in cfg.actions.workers} | extra
        result = []
        for w in rows(db, "SELECT * FROM workers WHERE project IN (:p,0)", p=project_id):
            if w["id"] in ids:
                info = Registration.model_validate_json(w.pop("info"))
                w["preferred"] = bool(w["preferred"])
                result.append(
                    dict(
                        **w,
                        **info.model_dump(),
                        online=w["last_seen"] > time.time() - 30,
                        remote=w["id"] in extra,
                    )
                )
        return result


@router.post("/workers/{worker}/{action}")
def control(
    request: Request,
    project_id: int,
    worker: str,
    action: Literal["pause", "drain", "resume", "prefer", "unprefer"],
) -> dict[str, bool]:
    with transaction(request.app.state.engine) as db:
        who, p = access(request, db, project_id, "admin")
        modes = {"pause": "paused", "drain": "draining", "resume": "active"}
        if action in modes:
            change = "UPDATE workers SET mode=:m WHERE project IN (:p,0) AND id=:w"
            values = dict(m=modes[action], p=p.id, w=worker)
        else:
            # Only workers that every repository shares can be preferred, and only one of them.
            change = "UPDATE workers SET preferred=:on WHERE project=0 AND id=:w"
            values = dict(on=action == "prefer", w=worker)
        if not db.execute(text(change), values).rowcount:
            raise HTTPException(404)
        if action == "prefer":
            db.execute(
                text("UPDATE workers SET preferred=0 WHERE project=0 AND id!=:w"), dict(w=worker)
            )
        audit(db, who.uid, "worker." + action, p.id, worker)
        return {"ok": True}
