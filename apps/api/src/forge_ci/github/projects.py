import json
from typing import Literal
from uuid import uuid4

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Query, Request
from forge_contracts.github import (
    ProjectInfo,
    PullDetail,
    PullInfo,
    PullJob,
    PullRun,
    Receipt,
    Role,
    RunState,
)
from sqlalchemy import Connection, text

from .auth import access, actor, audit, config
from .inbox import digest, enqueue
from .provider import SyncFailure
from .pulls import GitHubPulls
from .settings import Project

router = APIRouter(prefix="/api/v1/projects")
# Runs listed with each pull request.
RUNS = 12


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
        # A finished sync keeps a rate limit only to delay the next one.
        failure=latest["failure"] if latest and latest["status"] != "done" else None,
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


def runs_of(db: Connection, project: int, numbers: list[int]) -> dict[int, list[PullRun]]:
    """The newest runs of each pull request, newest first."""
    found: dict[int, dict[int, PullRun]] = {}
    for job in db.execute(
        # A rerun replaces the job it repeats.
        text("""SELECT * FROM actions_jobs j WHERE project=:p
        AND pull IN (SELECT value FROM json_each(:numbers)) AND NOT EXISTS
        (SELECT 1 FROM actions_jobs n WHERE n.project=:p AND n.pull=j.pull AND n.run_id=j.run_id
        AND n.name=j.name AND n.created>j.completed) ORDER BY run_id DESC,id"""),
        dict(p=project, numbers=json.dumps(numbers)),
    ).mappings():
        runs = found.setdefault(job["pull"], {})
        if job["run_id"] not in runs and len(runs) == RUNS:
            continue
        run = runs.setdefault(
            job["run_id"],
            PullRun(
                id=job["run_id"],
                workflow=job["workflow"],
                sha=job["sha"],
                created=job["created"],
                completed=0,
                states=[],
            ),
        )
        run.created = min(run.created, job["created"])
        # Null once any job is still open.
        if run.completed is not None:
            ended = job["completed"]
            run.completed = None if ended is None else max(run.completed, ended)
        state = RunState(**{k: job[k] for k in ("status", "conclusion", "runnable")})
        if state not in run.states:
            run.states.append(state)
    return {number: list(runs.values()) for number, runs in found.items()}


def read(
    request: Request,
    project_id: int,
    number: int | None,
    limit: int,
    offset: int,
    state: str = "open",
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
            state=state,
        )
        if not db.scalar(
            text("""SELECT active FROM projects WHERE id=:pid
            AND name=:name AND installation=:installation"""),
            params,
        ):
            raise HTTPException(404)
        # Of the closed ones, list only those that ran here.
        rows = (
            db.execute(
                text("""SELECT * FROM pulls WHERE project=:pid AND (number=:number
            OR (:number IS NULL AND state='open' AND :state IN ('open','all'))
            OR (:number IS NULL AND state='closed' AND :state IN ('closed','all')
                AND number IN (SELECT pull FROM actions_jobs WHERE project=:pid)))
            ORDER BY number DESC LIMIT :limit OFFSET :offset"""),
                params,
            )
            .mappings()
            .all()
        )
        runs = runs_of(db, p.id, [row["number"] for row in rows])
        result = []
        for row in rows:
            lanes = db.scalars(
                text("""SELECT DISTINCT lane FROM previews JOIN deliveries
                ON delivery_seq=seq WHERE project=:pid AND number=:number AND head_sha=:sha
                AND installation=:installation AND repo=:name ORDER BY lane"""),
                dict(params, number=row["number"], sha=row["head_sha"]),
            ).all()
            result.append(
                PullInfo(**row, simulated_lanes=list(lanes), runs=runs.get(row["number"], []))
            )
        return result


@router.get("/{project_id}/pulls")
def pulls(
    request: Request,
    project_id: int,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=2**31),
    state: Literal["open", "closed", "all"] = "open",
) -> list[PullInfo]:
    return read(request, project_id, None, limit, offset, state)


@router.get("/{project_id}/pulls/{number}")
def pull(request: Request, project_id: int, number: int) -> PullInfo:
    if not 0 < number < 2**63:
        raise HTTPException(404)
    result = read(request, project_id, number, 1, 0)
    if not result:
        raise HTTPException(404)
    return result[0]


def jobs_of(db: Connection, project: int, number: int) -> list[PullJob]:
    """Recent Actions jobs recorded for a pull request, newest run first."""
    found = (
        db.execute(
            text("""SELECT j.id,j.run_id,j.workflow,j.name,j.status,j.conclusion,j.runnable,
            j.sha,j.created,j.started,j.completed,j.url,runners.worker FROM actions_jobs j
            LEFT JOIN runners ON runners.id=substr(j.runner,7) AND j.runner LIKE 'forge-%'
            WHERE j.project=:p AND j.pull=:number
            ORDER BY j.run_id DESC, j.created DESC, j.id DESC LIMIT 200"""),
            dict(p=project, number=number),
        )
        .mappings()
        .all()
    )
    return [PullJob(**dict(row, runnable=bool(row["runnable"]))) for row in found]


@router.get("/{project_id}/pulls/{number}/detail")
def pull_detail(
    request: Request, project_id: int, number: int, refresh: bool = False
) -> PullDetail:
    if not 0 < number < 2**63:
        raise HTTPException(404)
    with request.app.state.engine.connect() as db:
        db.exec_driver_sql("BEGIN")
        _, p = access(request, db, project_id)
        params = dict(pid=p.id, installation=p.installation, name=p.name, number=number)
        if not db.scalar(
            text("""SELECT active FROM projects WHERE id=:pid
            AND name=:name AND installation=:installation"""),
            params,
        ):
            raise HTTPException(404)
        local_row = (
            db.execute(
                text("SELECT * FROM pulls WHERE project=:pid AND number=:number"),
                params,
            )
            .mappings()
            .first()
        )
        local_runs = runs_of(db, p.id, [number]).get(number, [])
        local_jobs = jobs_of(db, p.id, number)
        local_lanes: list[str] = []
        if local_row:
            local_lanes = list(
                db.scalars(
                    text("""SELECT DISTINCT lane FROM previews JOIN deliveries
                    ON delivery_seq=seq WHERE project=:pid AND number=:number AND head_sha=:sha
                    AND installation=:installation AND repo=:name ORDER BY lane"""),
                    dict(params, sha=local_row["head_sha"]),
                ).all()
            )

    pulls_api: GitHubPulls | None = getattr(request.app.state, "pulls_api", None)
    error_code: str | None = None
    if pulls_api is not None:
        try:
            live = pulls_api.detail(p, number, refresh=refresh)
            return PullDetail(
                **live,
                simulated_lanes=local_lanes,
                runs=local_runs,
                jobs=local_jobs,
            )
        except SyncFailure as exc:
            error_code = exc.code
            if not local_row:
                if exc.code in ("not_found", "access_denied"):
                    raise HTTPException(404) from None
                raise HTTPException(502) from None
        except (httpx.HTTPError, jwt.PyJWTError, OSError, ValueError, TypeError, KeyError):
            error_code = "provider_error"
            if not local_row:
                raise HTTPException(502) from None
    else:
        error_code = "unavailable"

    if not local_row:
        raise HTTPException(404)

    return PullDetail(
        number=local_row["number"],
        title=local_row["title"],
        author=local_row["author"],
        state=local_row["state"],
        draft=bool(local_row["draft"]),
        head_sha=local_row["head_sha"],
        base_sha=local_row["base_sha"],
        ref=local_row["ref"],
        fork=bool(local_row["fork"]),
        closed=local_row["closed"],
        merged=local_row["merged"],
        url=f"https://github.com/{p.name}/pull/{number}",
        simulated_lanes=local_lanes,
        runs=local_runs,
        jobs=local_jobs,
        github_available=False,
        github_error=error_code,
    )
