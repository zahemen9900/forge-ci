from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from forge_contracts.github import ProjectInfo, PullInfo, Receipt, Role
from sqlalchemy import Connection, text

from .auth import access, actor, audit, config
from .inbox import digest, enqueue
from .settings import Project

router = APIRouter(prefix="/api/v1/projects")


def with_runs(db: Connection) -> set[int]:
    """Repositories where CI has run, either as Actions jobs or as native pipelines."""
    return set(
        db.execute(
            text("SELECT project FROM actions_jobs UNION SELECT project FROM runs")
        ).scalars()
    )


def info(db: Connection, p: Project, role: Role, used: set[int]) -> ProjectInfo:
    args = dict(id=p.id, installation=p.installation, name=p.name)
    row = (
        db.execute(
            text("""SELECT active,synced FROM projects WHERE id=:id
        AND installation=:installation AND name=:name"""),
            args,
        )
        .mappings()
        .first()
    )
    latest = (
        db.execute(
            text("""SELECT status,failure FROM deliveries WHERE project=:id
        AND installation=:installation AND repo=:name ORDER BY seq DESC LIMIT 1"""),
            args,
        )
        .mappings()
        .first()
    )
    return ProjectInfo(
        id=p.id,
        name=p.name,
        role=role,
        active=bool(row and row["active"]),
        has_runs=p.id in used,
        synced=row["synced"] if row else None,
        sync_status=latest["status"] if latest else None,
        failure=latest["failure"] if latest else None,
    )


@router.get("")
def projects(request: Request) -> list[ProjectInfo]:
    with request.app.state.engine.connect() as db:
        who = actor(request, db)
        # The dashboard opens the first one. Sorting by time would move it while someone reads.
        used = with_runs(db)
        listed = sorted(config(request).projects, key=lambda p: p.id not in used)
        return [info(db, p, role, used) for p in listed if (role := who.role(p))]


@router.get("/{project_id}")
def project(request: Request, project_id: int) -> ProjectInfo:
    with request.app.state.engine.connect() as db:
        who, p = access(request, db, project_id)
        return info(db, p, who.role(p) or "viewer", with_runs(db))


@router.post("/{project_id}/sync", status_code=202)
def refresh(request: Request, project_id: int) -> Receipt:
    with request.app.state.engine.begin() as db:
        who, p = access(request, db, project_id, "sync")
        key = request.headers.get("idempotency-key", uuid4().hex)
        delivery = "sync:" + digest(f"{who.uid}:{p.id}:{key}")
        result = enqueue(db, delivery, digest(delivery), [p], "manual", "sync", {})
        if not result.duplicate:
            audit(db, who.uid, "sync", p.id, delivery)
        return result


def read(
    request: Request, project_id: int, number: int | None, limit: int, offset: int
) -> list[PullInfo]:
    with request.app.state.engine.connect() as db:
        db.exec_driver_sql("BEGIN")
        _, p = access(request, db, project_id)
        params = dict(
            pid=p.id,
            installation=p.installation,
            name=p.name,
            number=number,
            limit=limit,
            offset=offset,
        )
        if not db.scalar(
            text("""SELECT active FROM projects WHERE id=:pid
            AND name=:name AND installation=:installation"""),
            params,
        ):
            raise HTTPException(404)
        rows = db.execute(
            text("""SELECT * FROM pulls WHERE project=:pid
            AND ((:number IS NULL AND state='open') OR number=:number)
            ORDER BY number DESC LIMIT :limit OFFSET :offset"""),
            params,
        ).mappings()
        result = []
        for row in rows:
            lanes = db.scalars(
                text("""SELECT DISTINCT lane FROM previews JOIN deliveries
                ON delivery_seq=seq WHERE project=:pid AND number=:number AND head_sha=:sha
                AND installation=:installation AND repo=:name ORDER BY lane"""),
                dict(params, number=row["number"], sha=row["head_sha"]),
            ).all()
            result.append(PullInfo(**row, simulated_lanes=list(lanes)))
        return result


@router.get("/{project_id}/pulls")
def pulls(
    request: Request,
    project_id: int,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=2**31),
) -> list[PullInfo]:
    return read(request, project_id, None, limit, offset)


@router.get("/{project_id}/pulls/{number}")
def pull(request: Request, project_id: int, number: int) -> PullInfo:
    if not 0 < number < 2**63:
        raise HTTPException(404)
    result = read(request, project_id, number, 1, 0)
    if not result:
        raise HTTPException(404)
    return result[0]
