"""Workers can touch only their own live attempts."""

import hashlib
import hmac
import io
import json
import tarfile
import time
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from forge_contracts.jobs import SOURCE_LIMIT, Job, Registration, Result, relative
from sqlalchemy import Connection, text

from forge_ci.github.auth import config
from forge_ci.github.settings import Project

from .config import Snapshot, Worker
from .state import Row, cancel, catalog, current, one, recover, rows, settings, settle, transaction

router = APIRouter(prefix="/internal/v1")
OK = {"ok": True}


def identify(req: Request) -> tuple[Worker, Project]:
    headers = req.headers.getlist("authorization")
    if len(headers) != 1 or not headers[0].startswith("Bearer ") or len(headers[0]) < 39:
        raise HTTPException(401)
    digest = hashlib.sha256(headers[0][7:].encode()).hexdigest()
    cfg = settings(req)
    for w in cfg.workers:
        if hmac.compare_digest(w.token_digest, digest):
            for p in config(req).projects:
                if p.id == w.project:
                    catalog(cfg, p)
                    return w, p
    raise HTTPException(401)


@router.post("/register")
@router.post("/heartbeat")
def register(request: Request, body: Registration) -> Row:
    w, p = identify(request)
    with transaction(request.app.state.engine) as db:
        db.execute(
            text("""INSERT INTO workers(id,project,last_seen,info) VALUES(:id,:p,:now,:info)
            ON CONFLICT(id) DO UPDATE SET last_seen=:now,info=:info WHERE project=:p"""),
            dict(id=w.id, p=p.id, now=int(time.time()), info=body.model_dump_json()),
        )
        return one(db, "SELECT mode FROM workers WHERE id=:id AND project=:p", id=w.id, p=p.id)


@router.post("/boot")
def boot(request: Request) -> dict[str, bool]:
    """Settle any open attempts orphaned by a previous process of this serial worker."""
    w, _ = identify(request)
    with transaction(request.app.state.engine) as db:
        for a in rows(
            db,
            """SELECT attempts.*,run_id FROM attempts JOIN jobs ON jobs.id=job
            WHERE attempts.worker=:w AND ended IS NULL""",
            w=w.id,
        ):
            settle(db, a, "infrastructure_error")
    return OK


@router.post("/claim", response_model=None)
def claim(request: Request) -> Row | Response:
    w, p = identify(request)
    with transaction(request.app.state.engine) as db:
        recover(db)
        worker = one(db, "SELECT * FROM workers WHERE id=:id AND project=:p", id=w.id, p=p.id)
        info = Registration.model_validate_json(worker["info"])
        now = int(time.time())
        if (
            worker["mode"] != "active"
            or worker["last_seen"] <= now - 30
            or not info.ready
            or info.reason not in ("ready", "ok")
            or rows(db, "SELECT 1 FROM attempts WHERE ended IS NULL")
            or rows(db, "SELECT 1 FROM runners WHERE worker=:w AND ended IS NULL", w=w.id)
        ):
            return Response(status_code=204)
        for r in rows(
            db,
            """SELECT runs.*,jobs.id jid,jobs.spec FROM jobs JOIN runs
            ON jobs.run_id=runs.id WHERE jobs.status='queued' AND runs.project=:p
            ORDER BY jobs.rowid""",
            p=p.id,
        ):
            job = Job.model_validate_json(r["spec"])
            if not set(job.capabilities) <= set(info.capabilities) or info.free_mb < job.storage_mb:
                continue
            try:
                current(db, settings(request), p, r)
            except HTTPException:
                cancel(db, r["id"])
                continue
            aid = uuid4().hex
            db.execute(
                text("""INSERT INTO attempts(id,job,worker,status,started,expires,deadline)
              VALUES(:id,:j,:w,'leased',:now,:expires,:deadline)"""),
                dict(
                    id=aid,
                    j=r["jid"],
                    w=w.id,
                    now=now,
                    expires=now + min(45, job.timeout),
                    deadline=now + job.timeout,
                ),
            )
            db.execute(text("UPDATE jobs SET status='leased' WHERE id=:j"), dict(j=r["jid"]))
            db.execute(text("UPDATE runs SET status='running' WHERE id=:id"), dict(id=r["id"]))
            return dict(
                attempt_id=aid,
                job_id=r["jid"],
                run_id=r["id"],
                project_id=p.id,
                sha=r["sha"],
                source_digest=r["source_digest"],
                pipeline_digest=r["pipeline_digest"],
                job=job.model_dump(),
            )
        return Response(status_code=204)


def owned(req: Request, db: Connection, aid: str) -> tuple[Row, Project]:
    w, p = identify(req)
    return one(
        db,
        """SELECT a.*,j.run_id,j.spec FROM attempts a JOIN jobs j ON a.job=j.id
      JOIN runs r ON j.run_id=r.id WHERE a.id=:id AND a.worker=:w AND r.project=:p
      AND r.installation=:i AND r.repo=:n""",
        id=aid,
        w=w.id,
        p=p.id,
        i=p.installation,
        n=p.name,
    ), p


def live(req: Request, db: Connection, a: Row, p: Project) -> Snapshot:
    if a["ended"] is not None or a["expires"] <= time.time():
        raise HTTPException(409)
    run = one(db, "SELECT * FROM runs WHERE id=:id", id=a["run_id"])
    return current(db, settings(req), p, run)


@router.post("/attempts/{aid}/heartbeat")
def heartbeat(request: Request, aid: str) -> Row:
    with transaction(request.app.state.engine) as db:
        a, p = owned(request, db, aid)
        live(request, db, a, p)
        now = int(time.time())
        db.execute(
            text("UPDATE attempts SET expires=min(deadline,:exp) WHERE id=:id"),
            dict(exp=now + 45, id=aid),
        )
        db.execute(
            text("UPDATE workers SET last_seen=:now WHERE id=:id"), dict(now=now, id=a["worker"])
        )
        return {"cancel": False}


@router.post("/attempts/{aid}/start")
def start(request: Request, aid: str) -> Row:
    with transaction(request.app.state.engine) as db:
        a, p = owned(request, db, aid)
        live(request, db, a, p)
        db.execute(text("UPDATE attempts SET status='running' WHERE id=:id"), dict(id=aid))
        db.execute(text("UPDATE jobs SET status='running' WHERE id=:id"), dict(id=a["job"]))
    return OK


@router.get("/attempts/{aid}/source")
def source(request: Request, aid: str) -> Response:
    with request.app.state.engine.connect() as db:
        a, p = owned(request, db, aid)
        snapshot = live(request, db, a, p)
    try:
        with snapshot.path.open("rb") as stream:
            data = stream.read(SOURCE_LIMIT + 1)
        if len(data) > SOURCE_LIMIT or hashlib.sha256(data).hexdigest() != snapshot.digest:
            raise HTTPException(409)
        seen: set[str] = set()
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            for item in tar:
                if (
                    not item.isfile()
                    or not relative(item.name)
                    or item.name in seen
                    or len(seen) >= 50000
                    or item.sparse is not None
                ):
                    raise HTTPException(409)
                seen.add(item.name)
    except (tarfile.TarError, OSError, ValueError):
        raise HTTPException(409) from None
    return Response(data, media_type="application/x-tar", headers={"Cache-Control": "no-store"})


def validate_success(db: Connection, a: Row, body: Result) -> str:
    job = Job.model_validate_json(a["spec"])
    artifacts = rows(
        db, "SELECT * FROM evidence WHERE attempt=:id AND category='artifact'", id=a["id"]
    )
    if (
        a["status"] != "running"
        or [s.name for s in body.steps] != [s.name for s in job.steps]
        or any(s.status != "succeeded" or s.exit_code != 0 for s in body.steps)
        or {r["path"] for r in artifacts} != set(job.artifacts + job.junit)
        or job.outputs.keys() != body.outputs.keys()
        or any(
            type(body.outputs[k]) is not {"integer": int, "string": str, "boolean": bool}[v]
            for k, v in job.outputs.items()
        )
    ):
        raise HTTPException(409)
    if any(r["junit"] and json.loads(r["junit"])["failures"] for r in artifacts):
        return "failed"
    return "succeeded"


@router.post("/attempts/{aid}/finish")
def finish(request: Request, aid: str, body: Result) -> Row:
    digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    with transaction(request.app.state.engine) as db:
        a, p = owned(request, db, aid)
        if a["result"] == digest:
            return OK
        live(request, db, a, p)
        status = validate_success(db, a, body) if body.status == "succeeded" else body.status
        db.execute(
            text("""UPDATE attempts SET result=:hash,steps=:steps,outputs=:outputs
            WHERE id=:id"""),
            dict(
                hash=digest,
                steps=json.dumps([s.model_dump() for s in body.steps]),
                outputs=json.dumps(body.outputs),
                id=aid,
            ),
        )
        settle(db, a, status)
    return OK
