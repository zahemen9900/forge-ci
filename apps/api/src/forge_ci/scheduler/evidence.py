"""Bounded logs and artifacts. Rows are authoritative, files hold the bytes."""

import asyncio
import base64
import binascii
import hashlib
import json
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from forge_contracts.jobs import Job, Log, Upload
from sqlalchemy import Connection, text
from starlette.concurrency import run_in_threadpool

from forge_ci.actions import remote
from forge_ci.actions.state import KEEP
from forge_ci.github.auth import access

from .api import authorized
from .config import Scheduler
from .state import Row, one, rows, settings, transaction
from .worker import OK, live, owned

router = APIRouter()
API = "/api/v1"
BATCH = 200
ATTEMPT_LOG = 32 << 20
FILE_LIMIT = 4 << 20
DAYS = {"log": 14, "artifact": 7}
SECRETS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
    re.compile(r"\b(?:gh[pousr]_|github_pat_|forge_)[A-Za-z0-9_]{16,}"),
    re.compile(r"(?i)(?<=\bbearer )\s*\S+"),
    re.compile(r"(?i)(?<=://)[^/\s:@]*:[^/\s@]+(?=@)"),
    re.compile(
        r"(?i)((?:TOKEN|PASSWORD|SECRET|PRIVATE_KEY|ACCESS_KEY|API_KEY)[A-Z0-9_]*[\"']?\s*[=:]\s*)"
        r"(\"[^\"]*\"?|'[^']*'?|\S+)"
    ),
)


def redact(value: str) -> str:
    """Best effort only. Jobs must not be given secrets in the first place."""
    for pattern in SECRETS[:-1]:
        value = pattern.sub("[redacted]", value)
    return SECRETS[-1].sub(r"\1[redacted]", value)


def location(cfg: Scheduler, category: str, name: str) -> Path:
    # Names are server-generated hex identifiers, never request input.
    if not re.fullmatch("[0-9a-f]{32}", name):
        raise HTTPException(404)
    folder = cfg.root / category
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder / name


def reserve(db: Connection, cfg: Scheduler, category: str, need: int) -> None:
    """Drop expired then oldest finished evidence. Never touch a live attempt."""
    limit = cfg.logs_bytes if category == "log" else cfg.artifacts_bytes
    used = one(db, "SELECT coalesce(sum(size),0) n FROM evidence WHERE category=:c", c=category)[
        "n"
    ]
    cutoff = time.time() - DAYS[category] * 86400
    for a in rows(
        db,
        """SELECT attempt,sum(evidence.size) size,max(attempts.ended) ended,
        group_concat(evidence.id) ids FROM evidence JOIN attempts ON attempts.id=attempt
        WHERE category=:c AND ended IS NOT NULL GROUP BY attempt ORDER BY ended""",
        c=category,
    ):
        if a["ended"] > cutoff and used + need <= limit:
            break
        names = [a["attempt"]] if category == "log" else a["ids"].split(",")
        for name in names:
            location(cfg, category, name).unlink(missing_ok=True)
        db.execute(
            text("DELETE FROM evidence WHERE attempt=:a AND category=:c"),
            dict(a=a["attempt"], c=category),
        )
        used -= a["size"]
    if used + need > limit:
        raise HTTPException(507)


@router.post("/internal/v1/attempts/{aid}/logs")
def append(request: Request, aid: str, body: Log) -> Row:
    data = redact(body.text).encode()
    digest = hashlib.sha256(body.step.encode() + b"\0" + data).hexdigest()
    cfg = settings(request)
    with transaction(request.app.state.engine) as db:
        a, p = owned(request, db, aid)
        live(request, db, a, p)
        if a["status"] != "running":
            raise HTTPException(409)
        if body.step not in {s.name for s in Job.model_validate_json(a["spec"]).steps}:
            raise HTTPException(409)
        prior = rows(
            db,
            "SELECT sha256 FROM evidence WHERE attempt=:a AND category='log' AND seq=:s",
            a=aid,
            s=body.seq,
        )
        if prior:
            if prior[0]["sha256"] != digest:
                raise HTTPException(409)
            return OK
        if a["truncated"]:
            return OK
        total = one(
            db,
            """SELECT coalesce(max(seq),0) seq,coalesce(sum(size),0) size FROM evidence
            WHERE attempt=:a AND category='log'""",
            a=aid,
        )
        if body.seq != total["seq"] + 1:
            raise HTTPException(409)
        if total["size"] + len(data) > ATTEMPT_LOG:
            db.execute(text("UPDATE attempts SET truncated=1 WHERE id=:a"), dict(a=aid))
            return OK
        reserve(db, cfg, "log", len(data))
        file = location(cfg, "log", aid)
        file.touch(mode=0o600)
        with file.open("r+b") as stream:
            # Overwrite anything left by a write whose transaction never committed.
            stream.truncate(total["size"])
            stream.seek(total["size"])
            stream.write(data)
        db.execute(
            text("""INSERT INTO evidence VALUES(:id,:a,'log',:path,:seq,:step,:now,:size,
            :sha,NULL)"""),
            dict(
                id=uuid4().hex,
                a=aid,
                path=str(body.seq),
                seq=body.seq,
                step=body.step,
                now=int(time.time()),
                size=len(data),
                sha=digest,
            ),
        )
    return OK


def junit(data: bytes) -> str:
    try:
        root = fromstring(data, forbid_dtd=True)
        cases = list(root.iter("testcase"))
    except (ParseError, DefusedXmlException, ValueError, LookupError):
        raise HTTPException(422) from None
    if root.tag not in ("testsuite", "testsuites"):
        raise HTTPException(422)
    bad = sum(c.find("failure") is not None or c.find("error") is not None for c in cases)
    # Collection errors can be reported on a suite with no matching test case.
    declared = 0
    for suite in root.iter("testsuite"):
        for name in ("failures", "errors"):
            value = suite.get(name, "0")
            declared += int(value) if value.isascii() and value.isdigit() else 0
    return json.dumps({"tests": len(cases), "failures": max(bad, min(declared, 1))})


@router.post("/internal/v1/attempts/{aid}/artifacts")
def upload(request: Request, aid: str, body: Upload) -> Row:
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422) from None
    if len(data) > FILE_LIMIT:
        raise HTTPException(413)
    digest = hashlib.sha256(data).hexdigest()
    cfg = settings(request)
    with transaction(request.app.state.engine) as db:
        a, p = owned(request, db, aid)
        live(request, db, a, p)
        job = Job.model_validate_json(a["spec"])
        if a["status"] != "running" or body.path not in job.artifacts + job.junit:
            raise HTTPException(409)
        prior = rows(
            db,
            """SELECT sha256 FROM evidence WHERE attempt=:a AND category='artifact'
            AND path=:p""",
            a=aid,
            p=body.path,
        )
        if prior:
            if prior[0]["sha256"] != digest:
                raise HTTPException(409)
            return OK
        report = junit(data) if body.path in job.junit else None
        reserve(db, cfg, "artifact", len(data))
        name = uuid4().hex
        file = location(cfg, "artifact", name)
        file.touch(mode=0o600)
        file.write_bytes(data)
        db.execute(
            text("""INSERT INTO evidence VALUES(:id,:a,'artifact',:path,NULL,NULL,:now,:size,
            :sha,:junit)"""),
            dict(
                id=name,
                a=aid,
                path=body.path,
                now=int(time.time()),
                size=len(data),
                sha=digest,
                junit=report,
            ),
        )
    return OK


def batch(request: Request, job: str, attempt: str, after: int) -> tuple[list[Row], bool]:
    """Authorize every read so revoked access also ends an open stream."""
    with request.app.state.engine.connect() as db:
        db.exec_driver_sql("BEGIN")
        authorized(request, db, one(db, "SELECT run_id FROM jobs WHERE id=:j", j=job)["run_id"])
        a = one(db, "SELECT ended FROM attempts WHERE id=:a AND job=:j", a=attempt, j=job)
        offset = one(
            db,
            """SELECT coalesce(sum(size),0) n FROM evidence WHERE attempt=:a
            AND category='log' AND seq<=:s""",
            a=attempt,
            s=after,
        )["n"]
        found = rows(
            db,
            """SELECT seq,step,created,size FROM evidence WHERE attempt=:a AND category='log'
            AND seq>:s ORDER BY seq LIMIT :n""",
            a=attempt,
            s=after,
            n=BATCH,
        )
        if found:
            with location(settings(request), "log", attempt).open("rb") as stream:
                stream.seek(offset)
                for row in found:
                    row["text"] = stream.read(row.pop("size")).decode(errors="replace")
    return found, a["ended"] is not None


@router.get(API + "/jobs/{job}/logs")
def logs(request: Request, job: str, attempt_id: str, after: int = 0) -> list[Row]:
    return batch(request, job, attempt_id, after)[0]


@router.get(API + "/jobs/{job}/logs/stream")
async def stream(request: Request, job: str, attempt_id: str, after: int = 0) -> Response:
    resume = request.headers.get("last-event-id", "")
    if resume:
        if not re.fullmatch("[0-9]{1,7}", resume):
            raise HTTPException(422)
        after = int(resume)
    # Fail with a normal status before the stream starts.
    first = await run_in_threadpool(batch, request, job, attempt_id, after)

    async def events() -> AsyncIterator[str]:
        cursor, (found, ended), quiet = after, first, 0
        while True:
            for row in found:
                cursor = row["seq"]
                yield f"id: {cursor}\ndata: {json.dumps(row)}\n\n"
            if ended and len(found) < BATCH:
                yield "event: end\ndata: {}\n\n"
                return
            if not found:
                quiet += 1
                if quiet % 15 == 0:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(1)
            if await request.is_disconnected():
                return
            try:
                found, ended = await run_in_threadpool(batch, request, job, attempt_id, cursor)
            except HTTPException:
                return

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@router.get(API + "/runs/{rid}/artifacts")
def artifacts(request: Request, rid: str) -> list[Row]:
    with request.app.state.engine.connect() as db:
        authorized(request, db, rid)
        found = rows(
            db,
            """SELECT evidence.id,attempt attempt_id,path,size,sha256,junit FROM evidence
            JOIN attempts ON attempts.id=attempt JOIN jobs ON jobs.id=attempts.job
            WHERE run_id=:r AND category='artifact' ORDER BY evidence.created,path""",
            r=rid,
        )
    return [dict(r, junit=json.loads(r["junit"]) if r["junit"] else None) for r in found]


@router.get(API + "/artifacts/{eid}/download")
def download(request: Request, eid: str) -> FileResponse:
    with request.app.state.engine.connect() as db:
        row = one(
            db,
            """SELECT path,run_id FROM evidence JOIN attempts ON attempts.id=attempt
            JOIN jobs ON jobs.id=attempts.job WHERE evidence.id=:e AND category='artifact'""",
            e=eid,
        )
        authorized(request, db, row["run_id"])
        file = location(settings(request), "artifact", eid)
    if not file.is_file():
        raise HTTPException(404)
    return FileResponse(
        file,
        media_type="application/octet-stream",
        filename=row["path"].rsplit("/", 1)[-1],
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get(API + "/storage")
def storage(request: Request, project_id: int) -> Row:
    with request.app.state.engine.connect() as db:
        access(request, db, project_id)
        used = {
            r["category"]: r["n"]
            for r in rows(
                db,
                """SELECT category,sum(size) n FROM evidence JOIN attempts ON attempts.id=attempt
                JOIN jobs ON jobs.id=attempts.job JOIN runs ON runs.id=jobs.run_id
                WHERE runs.project=:p GROUP BY category""",
                p=project_id,
            )
        }
        cfg = request.app.state.settings.actions
        ids = {w.id for w in cfg.workers} | remote.names(db) if cfg else set()
        measured = {
            r["id"]
            for r in rows(db, "SELECT id FROM workers WHERE project=0 AND measured IS NOT NULL")
        } & ids
        caches = rows(db, "SELECT worker,size FROM cache_usage WHERE project=:p", p=project_id)
        # Runners are deleted after the same time, so this is a sliding window.
        old = int(time.time()) - KEEP
        network = one(
            db,
            """SELECT sum(received) received,sum(sent) sent,min(started) since FROM runners
            WHERE project=:p AND sent IS NOT NULL AND started>=:old""",
            p=project_id,
            old=old,
        )
        traffic = {
            r.pop("worker"): r
            for r in rows(
                db,
                """SELECT worker,sum(received) received,sum(sent) sent,min(started) since
                FROM runners WHERE project=:p AND sent IS NOT NULL AND started>=:old
                GROUP BY worker""",
                p=project_id,
                old=old,
            )
        }
    return dict(
        logs=used.get("log", 0),
        artifacts=used.get("artifact", 0),
        # Null until a worker has measured, so the dashboard does not claim zero.
        cache=sum(c["size"] for c in caches if c["worker"] in measured) if measured else None,
        unmeasured=len(ids - measured),
        network=network if network["since"] is not None else None,
        workers={
            w: dict(
                cache=sum(c["size"] for c in caches if c["worker"] == w) if w in measured else None,
                network=traffic.get(w),
            )
            for w in sorted(ids)
        },
    )
