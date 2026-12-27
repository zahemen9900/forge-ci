"""All scheduling decisions run inside the same SQLite write transaction."""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from fnmatch import fnmatchcase
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request
from forge_contracts.jobs import Pipeline, Trigger
from sqlalchemy import Connection, Engine, text

from forge_ci.github.settings import Project

from .config import Catalog, Scheduler, Snapshot

type Row = dict[str, Any]
ACTIVE = ("leased", "running")
OPEN = ("queued", "pending", *ACTIVE, "blocked")


@contextmanager
def transaction(engine: Engine) -> Iterator[Connection]:
    with engine.begin() as db:
        db.exec_driver_sql("BEGIN IMMEDIATE")
        yield db


def rows(db: Connection, sql: str, **params: Any) -> list[Row]:
    return [dict(r) for r in db.execute(text(sql), params).mappings()]


def one(db: Connection, sql: str, **params: Any) -> Row:
    result = rows(db, sql, **params)
    if not result:
        raise HTTPException(404)
    return result[0]


def settings(request: Request) -> Scheduler:
    cfg: Scheduler | None = request.app.state.settings.scheduler
    if not cfg:
        raise HTTPException(503)
    return cfg


def catalog(cfg: Scheduler, p: Project) -> Catalog:
    for item in cfg.projects:
        if (item.id, item.installation) == (p.id, p.installation):
            return item
    raise HTTPException(404)


def resolve(
    db: Connection, cfg: Scheduler, p: Project, target: Trigger
) -> tuple[Pipeline, Snapshot]:
    item = catalog(cfg, p)
    pipeline = next((x for x in item.pipelines if x.id == target.pipeline), None)
    source = item.sources.get(target.sha)
    pr = one(
        db,
        """SELECT pulls.* FROM pulls JOIN projects ON projects.id=pulls.project
        WHERE active=1 AND installation=:installation AND name=:repo AND
        project=:project AND number=:number""",
        installation=p.installation,
        repo=p.name,
        project=p.id,
        number=target.number,
    )
    if pr["fork"]:
        raise HTTPException(403)
    if (
        not pipeline
        or not source
        or pipeline.digest != target.pipeline_digest
        or "manual" not in pipeline.triggers
        or pr["draft"]
        or pr["state"] != "open"
        or pr["head_sha"] != target.sha
        or not any(fnmatchcase(pr["ref"], b) for b in pipeline.branches)
    ):
        raise HTTPException(409)
    return pipeline, source


def target_of(run: Row) -> Trigger:
    return Trigger(**{k: run[k] for k in Trigger.model_fields})


def current(db: Connection, cfg: Scheduler, p: Project, run: Row) -> Snapshot:
    _, source = resolve(db, cfg, p, target_of(run))
    if (p.installation, p.name, source.digest) != (
        run["installation"],
        run["repo"],
        run["source_digest"],
    ):
        raise HTTPException(409)
    return source


def cancel(db: Connection, rid: str) -> None:
    params = {"id": rid, "now": int(time.time())}
    db.execute(
        text("""UPDATE attempts SET status='canceled',ended=:now
      WHERE ended IS NULL AND job IN (SELECT id FROM jobs WHERE run_id=:id)"""),
        params,
    )
    db.execute(
        text("""UPDATE jobs SET status='canceled' WHERE run_id=:id AND
      status IN ('pending','queued','leased','running','blocked')"""),
        params,
    )
    db.execute(text("UPDATE runs SET status='canceled' WHERE id=:id"), params)


def refresh(db: Connection, rid: str) -> None:
    jobs = {r["id"]: r["status"] for r in rows(db, "SELECT * FROM jobs WHERE run_id=:id", id=rid)}
    deps = rows(
        db,
        """SELECT * FROM dependencies JOIN jobs ON jobs.id=dependencies.job
        WHERE jobs.run_id=:id""",
        id=rid,
    )
    changed = True
    while changed:
        changed = False
        for jid, status in jobs.items():
            if status != "pending":
                continue
            parents = [jobs[d["prerequisite"]] for d in deps if d["job"] == jid]
            if any(s in OPEN for s in parents):
                continue
            jobs[jid] = "queued" if all(s == "succeeded" for s in parents) else "skipped"
            db.execute(text("UPDATE jobs SET status=:s WHERE id=:id"), dict(s=jobs[jid], id=jid))
            changed = True
    values = set(jobs.values())
    if values & set(OPEN):
        state = "queued" if values <= {"queued", "pending"} else "running"
    else:
        state = next(
            (
                s
                for s in ("failed", "timed_out", "infrastructure_error", "canceled", "skipped")
                if s in values
            ),
            "succeeded",
        )
    db.execute(text("UPDATE runs SET status=:s WHERE id=:id"), dict(s=state, id=rid))


def enqueue(db: Connection, cfg: Scheduler, p: Project, target: Trigger, key: str | None) -> str:
    if key:
        prior = rows(db, "SELECT * FROM runs WHERE request_key=:k", k=key)
        if prior:
            if target_of(prior[0]) != target:
                raise HTTPException(409)
            return str(prior[0]["id"])
    pipeline, source = resolve(db, cfg, p, target)
    group = f"{pipeline.concurrency or pipeline.id}/{target.number}"
    if pipeline.cancel_superseded:
        for r in rows(
            db,
            """SELECT id FROM runs WHERE project=:p AND group_id=:g AND
               status IN ('queued','running','blocked')""",
            p=p.id,
            g=group,
        ):
            cancel(db, r["id"])
    rid = uuid4().hex
    db.execute(
        text("""INSERT INTO runs VALUES(:id,:p,:installation,:repo,:number,:sha,
        :source,:pipeline,:pipeline_digest,:definition,:group_id,:state,:now,:key)"""),
        dict(
            id=rid,
            p=p.id,
            installation=p.installation,
            repo=p.name,
            **target.model_dump(),
            source=source.digest,
            definition=pipeline.model_dump_json(),
            group_id=group,
            state="blocked" if pipeline.approval else "queued",
            now=int(time.time()),
            key=key,
        ),
    )
    jobs = {uuid4().hex: j for j in pipeline.expand()}
    for jid, j in jobs.items():
        db.execute(
            text("INSERT INTO jobs VALUES(:id,:rid,:spec,'pending')"),
            dict(id=jid, rid=rid, spec=j.model_dump_json()),
        )
    for jid, j in jobs.items():
        for parent, dep in jobs.items():
            if dep.id in j.needs:
                db.execute(
                    text("INSERT INTO dependencies VALUES(:job,:parent)"),
                    dict(job=jid, parent=parent),
                )
    if not pipeline.approval:
        refresh(db, rid)
    return rid


def settle(db: Connection, a: Row, state: str) -> None:
    db.execute(
        text("""UPDATE attempts SET status=:s,ended=:now WHERE id=:id"""),
        dict(s=state, now=int(time.time()), id=a["id"]),
    )
    if (
        state == "infrastructure_error"
        and one(db, "SELECT count(*) n FROM attempts WHERE job=:j", j=a["job"])["n"] < 2
    ):
        state = "queued"
    db.execute(text("UPDATE jobs SET status=:s WHERE id=:j"), dict(s=state, j=a["job"]))
    refresh(db, a["run_id"])


def recover(db: Connection) -> None:
    for a in rows(
        db,
        """SELECT attempts.*,run_id FROM attempts JOIN jobs ON jobs.id=job
             WHERE ended IS NULL AND expires<=:now""",
        now=int(time.time()),
    ):
        settle(db, a, "timed_out" if a["deadline"] <= time.time() else "infrastructure_error")
