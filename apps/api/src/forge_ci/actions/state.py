"""Mirror queued jobs and own the single runner slot."""

import logging
import time
from typing import Any
from uuid import uuid4

import httpx
import jwt
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from forge_ci.github.inbox import digest, enqueue
from forge_ci.github.provider import SyncFailure as SyncFailure
from forge_ci.github.settings import GitHub, Project
from forge_ci.scheduler.state import Row, rows, transaction

from .config import Actions
from .provider import GitHubActions

logger = logging.getLogger("uvicorn.error")
# Longer than the worker keeps a job without us, so an API restart never loses one.
LEASE = 90
IDLE = 120
KEEP = 30 * 86400
RESYNC = 300
FAILURES = (
    SyncFailure,
    httpx.HTTPError,
    jwt.PyJWTError,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
)


def runnable(job: dict[str, Any], cfg: Actions) -> bool:
    """Every requested label must be ours, including the one that opts in."""
    labels = set(job["labels"])
    return bool(job["trusted"] and cfg.label in labels and labels <= set(cfg.labels))


def save(db: Connection, cfg: Actions, job: dict[str, Any], now: int) -> None:
    db.execute(
        text("""INSERT INTO actions_jobs VALUES(:id,:project,:run_id,:workflow,:name,:branch,:sha,
        :event,:url,:status,:conclusion,:runnable,:runner,:created,:started,:completed,:seen)
        ON CONFLICT(id) DO UPDATE SET status=:status,conclusion=:conclusion,runner=:runner,
        started=:started,completed=:completed,seen=:seen"""),
        {k: v for k, v in job.items() if k not in ("labels", "trusted")}
        | dict(runnable=runnable(job, cfg), seen=now),
    )


def refresh(engine: Engine, cfg: Actions, api: GitHubActions, p: Project) -> None:
    """Replace the view of one repository. Never hold a transaction during a request."""
    now = int(time.time())
    if not api.private(p):
        with transaction(engine) as db:
            db.execute(text("UPDATE actions_jobs SET runnable=0 WHERE project=:p"), dict(p=p.id))
        raise SyncFailure("public_repository")
    jobs = [j for j in api.open_jobs(p) if cfg.label in j["labels"]]
    current = {j["id"] for j in jobs}
    with engine.connect() as db:
        gone = [
            r["id"]
            for r in rows(
                db, "SELECT id FROM actions_jobs WHERE project=:p AND status!='completed'", p=p.id
            )
            if r["id"] not in current
        ]
    for job in gone:
        try:
            jobs.append(api.one_job(p, job))
        except SyncFailure as exc:
            if exc.code != "access_denied":
                raise
            with transaction(engine) as db:
                db.execute(
                    text("""UPDATE actions_jobs SET status='completed',conclusion='removed'
                    WHERE id=:id"""),
                    dict(id=job),
                )
    with transaction(engine) as db:
        for job in jobs:
            save(db, cfg, job, now)
            if job["runner"]:
                db.execute(
                    text("""UPDATE runners SET job=:job WHERE project=:p AND 'forge-'||id=:name"""),
                    dict(job=job["id"], p=p.id, name=job["runner"]),
                )


def expire(db: Connection) -> None:
    now = int(time.time())
    db.execute(
        text("""UPDATE runners SET ended=:now,
        status=CASE WHEN deadline<=:now THEN 'timed_out' ELSE 'infrastructure_error' END
        WHERE ended IS NULL AND expires<=:now"""),
        dict(now=now),
    )


def tidy(engine: Engine, cfg: GitHub, api: GitHubActions) -> None:
    """Stop runners that never got a job and remove leftovers from GitHub."""
    now = int(time.time())
    projects = {p.id: p for p in cfg.projects}
    with transaction(engine) as db:
        expire(db)
        idle = rows(
            db,
            """SELECT * FROM runners WHERE ended IS NULL AND job IS NULL AND stop=0
            AND github_id IS NOT NULL AND started<=:old""",
            old=now - IDLE,
        )
        stale = rows(
            db,
            "SELECT * FROM runners WHERE ended IS NOT NULL AND cleaned=0 AND github_id IS NOT NULL",
        )
        # The last job stays, so a quiet repository is still known to have used CI.
        db.execute(
            text("""DELETE FROM actions_jobs WHERE seen<:old AND id NOT IN
            (SELECT max(id) FROM actions_jobs WHERE status='completed' GROUP BY project)"""),
            dict(old=now - KEEP),
        )
        db.execute(text("DELETE FROM runners WHERE ended<:old"), dict(old=now - KEEP))
    for r in idle:
        if (p := projects.get(r["project"])) and not api.busy(p, r["github_id"]):
            with transaction(engine) as db:
                db.execute(text("UPDATE runners SET stop=1 WHERE id=:id"), dict(id=r["id"]))
    for r in stale:
        if p := projects.get(r["project"]):
            api.delete_runner(p, r["github_id"])
        with transaction(engine) as db:
            db.execute(text("UPDATE runners SET cleaned=1 WHERE id=:id"), dict(id=r["id"]))


def resync(engine: Engine, cfg: GitHub) -> None:
    """Keep pull requests current without requiring webhooks."""
    now = int(time.time())
    with transaction(engine) as db:
        for p in cfg.projects:
            key = f"poll:{p.id}:{now // RESYNC}"
            enqueue(db, key, digest(key), [p], "manual", "sync", {})
        old = dict(old=now - 86400)
        db.execute(
            text("""DELETE FROM deliveries WHERE delivery LIKE 'poll:%' AND
            status IN ('done','failed','superseded') AND delivery IN
            (SELECT id FROM receipts WHERE received<:old)"""),
            old,
        )
        db.execute(
            text("""DELETE FROM receipts WHERE id LIKE 'poll:%' AND received<:old AND id NOT IN
            (SELECT delivery FROM deliveries)"""),
            old,
        )


def poll(
    engine: Engine, github: GitHub, cfg: Actions, api: GitHubActions, quiet: float = 0
) -> dict[int, str]:
    """Return a failure code per repository. One bad repository cannot stop the others.

    Repositories with unfinished jobs are always read. Others wait `quiet` seconds.
    """
    with engine.connect() as db:
        busy = {
            r["project"]
            for r in rows(db, "SELECT DISTINCT project FROM actions_jobs WHERE status!='completed'")
        }
    for p in github.projects:
        if p.id not in busy and time.monotonic() - api.polled.get(p.id, -quiet) < quiet:
            continue
        api.polled[p.id] = time.monotonic()
        try:
            refresh(engine, cfg, api, p)
            api.failures.pop(p.id, None)
        except FAILURES as exc:
            api.failures[p.id] = exc.code if isinstance(exc, SyncFailure) else "provider_error"
    try:
        tidy(engine, github, api)
    except FAILURES as exc:
        logger.warning("Runner cleanup failed: %s", type(exc).__name__)
    return dict(api.failures)


def reserve(engine: Engine, cfg: GitHub, actions: Actions, worker: str) -> Row | None:
    """Take one slot on this worker for the oldest waiting job that still needs a runner."""
    now = int(time.time())
    ids = [p.id for p in cfg.projects]
    try:
        with transaction(engine) as db:
            expire(db)
            if rows(
                db, "SELECT 1 FROM attempts WHERE worker=:w AND ended IS NULL", w=worker
            ) or rows(db, "SELECT 1 FROM runners WHERE worker=:w AND ended IS NULL", w=worker):
                return None
            # Count active unassigned runners per project so multiple workers never
            # spin up more runners than there are queued jobs waiting for them.
            in_flight = {
                r["project"]: r["count"]
                for r in rows(
                    db,
                    """SELECT project, count(*) AS count FROM runners
                    WHERE ended IS NULL AND job IS NULL GROUP BY project""",
                )
            }
            # Require a poll newer than this repository's last runner. Otherwise a
            # job that already finished could still look queued.
            waiting = rows(
                db,
                """SELECT * FROM actions_jobs j WHERE status='queued' AND runnable=1
                AND seen>=:fresh AND seen>coalesce(
                  (SELECT max(ended) FROM runners r WHERE r.project=j.project),0)
                ORDER BY created,id""",
                fresh=now - 120,
            )
            queued_per_project: dict[int, int] = {}
            for item in waiting:
                if item["project"] in ids:
                    queued_per_project[item["project"]] = (
                        queued_per_project.get(item["project"], 0) + 1
                    )
            job = next(
                (
                    j
                    for j in waiting
                    if j["project"] in ids
                    and queued_per_project[j["project"]] > in_flight.get(j["project"], 0)
                ),
                None,
            )
            if not job:
                return None
            row = dict(
                id=uuid4().hex,
                project=job["project"],
                worker=worker,
                now=now,
                expires=now + LEASE,
                deadline=now + actions.timeout,
            )
            db.execute(
                text("""INSERT INTO runners(id,project,worker,status,started,expires,deadline)
                VALUES(:id,:project,:worker,'starting',:now,:expires,:deadline)"""),
                row,
            )
            return row
    except IntegrityError:
        return None


def finish(db: Connection, rid: str, status: str) -> None:
    db.execute(
        text("UPDATE runners SET status=:s,ended=:now WHERE id=:id AND ended IS NULL"),
        dict(s=status, now=int(time.time()), id=rid),
    )


def watch(
    engine: Engine, github: GitHub, cfg: Actions, api: GitHubActions
) -> tuple[float, dict[int, str]]:
    """One background cycle. Returns the next delay and any repository failures."""
    known = dict(api.failures)
    try:
        resync(engine, github)
        failures = poll(engine, github, cfg, api, 2 * len(github.projects))
    except SQLAlchemyError:
        return 15, {}
    for project, code in failures.items():
        if known.get(project) == code:
            continue
        logger.warning("Repository %s: %s", project, code)
    if "rate_limited" in failures.values():
        return 120, failures
    return 10, failures
