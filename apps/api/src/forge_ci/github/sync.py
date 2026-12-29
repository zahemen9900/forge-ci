"""Durable, serial reconciliation. Never hold a write lock over an HTTP request."""

import asyncio
import json
import random
import time
from collections.abc import Callable
from functools import partial
from typing import Any

import httpx
import jwt
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from forge_ci.config import Settings

from .checks import queued
from .inbox import digest
from .provider import SyncFailure, app_jwt, snapshot
from .settings import Project


def claim(engine: Engine) -> dict[str, Any] | None:
    now = int(time.time())
    with engine.begin() as db:
        row = (
            db.execute(
                text("""UPDATE deliveries SET status='processing',attempts=attempts+1,
            due=:deadline WHERE seq=(SELECT d.seq FROM deliveries d
            WHERE d.status IN ('pending','processing') AND d.due<=:now
            AND NOT EXISTS (SELECT 1 FROM deliveries pause
                WHERE pause.installation=d.installation AND pause.failure='rate_limited'
                AND pause.due>:now)
            ORDER BY d.seq LIMIT 1)
            RETURNING *"""),
                dict(now=now, deadline=now + 180),
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        generation = db.scalar(
            text("""UPDATE projects SET generation=generation+1
            WHERE id=:project RETURNING generation"""),
            dict(row),
        )
        return dict(row, generation=generation)


def unknown(engine: Engine, project: int, seen: set[int]) -> list[int]:
    """Closed ones GitHub was not asked about yet, and any that ran here unnoticed."""
    with engine.connect() as db:
        found = db.scalars(
            text("""SELECT number FROM pulls WHERE project=:p AND closed IS NULL
            UNION SELECT pull FROM actions_jobs WHERE project=:p AND pull IS NOT NULL
            AND pull NOT IN (SELECT number FROM pulls WHERE project=:p) ORDER BY 1 DESC"""),
            dict(p=project),
        ).all()
    # Each one is a request, so spread a long list over several syncs. Half of them are
    # picked at random, because numbers that GitHub refuses would hold the first places.
    left = [n for n in found if n not in seen]
    return left[:10] + random.sample(left[10:], min(10, len(left[10:])))


def eligible(item: dict[str, Any], pulls: list[dict[str, Any]]) -> bool:
    if item["event"] == "push":
        return bool(item["head_sha"] != "0" * 40)
    if item["event"] == "pull_request" and item["action"] != "closed":
        return any(
            p["number"] == item["number"]
            and p["state"] == "open"
            and p["head_sha"] == item["head_sha"]
            and not p["fork"]
            and not p["draft"]
            for p in pulls
        )
    return bool(item["event"] == "check_run")


def finish(
    engine: Engine,
    item: dict[str, Any],
    project: Project | None,
    pulls: list[dict[str, Any]],
    failure: SyncFailure | None,
    base: str | None,
    limit: SyncFailure | None = None,
) -> None:
    now = int(time.time())
    with engine.begin() as db:
        db.exec_driver_sql("BEGIN IMMEDIATE")
        current = db.scalar(text("""SELECT generation FROM projects WHERE id=:project"""), item)
        if current != item["generation"]:
            db.execute(
                text("""UPDATE deliveries SET status='superseded' WHERE seq=:seq
                AND status='processing' AND attempts=:attempts"""),
                item,
            )
            return
        if failure or not project:
            code = failure.code if failure else "configuration_changed"
            # GitHub can refuse a repository for a short time after the app is installed.
            # Access stays closed below while this is tried again.
            retry = code != "configuration_changed" and item["attempts"] < 5
            delay = max(2 ** item["attempts"], failure.delay if failure else 0)
            db.execute(
                text("""UPDATE deliveries SET status=:result,failure=:code,due=:next
                WHERE seq=:seq"""),
                dict(item, result="pending" if retry else "failed", code=code, next=now + delay),
            )
            if code in ("access_denied", "configuration_changed"):
                db.execute(text("UPDATE projects SET active=0 WHERE id=:project"), item)
            return
        db.execute(text("UPDATE pulls SET state='closed' WHERE project=:project"), item)
        if pulls:
            db.execute(
                text("""INSERT INTO pulls VALUES (:project,:number,:title,:author,
                :state,:draft,:head_sha,:base_sha,:ref,:fork,:closed,:merged)
                ON CONFLICT(project,number) DO UPDATE SET state=excluded.state,
                title=excluded.title,author=excluded.author,draft=excluded.draft,
                head_sha=excluded.head_sha,base_sha=excluded.base_sha,ref=excluded.ref,
                fork=excluded.fork,closed=excluded.closed,merged=excluded.merged"""),
                pulls,
            )
        db.execute(
            text("""UPDATE projects SET active=1,synced=:now
            WHERE id=:project"""),
            dict(item, now=now),
        )
        # A done delivery with a rate limit still makes the next ones wait.
        db.execute(
            text("UPDATE deliveries SET status='done',failure=:code,due=:next WHERE seq=:seq"),
            dict(item, code=limit and limit.code, next=now + (limit.delay if limit else 0)),
        )
        if eligible(item, pulls) and digest(json.dumps(project.lanes)) == item["pipeline_digest"]:
            url = f"{base}/pulls?project={project.id}" if base else None
            for lane in project.lanes:
                payload = queued(lane, item["head_sha"], url)
                db.execute(
                    text("INSERT INTO previews VALUES (:seq,:lane,:payload)"),
                    dict(seq=item["seq"], lane=lane, payload=json.dumps(payload)),
                )


def process_one(
    engine: Engine, settings: Settings, http: httpx.Client, signer: Callable[[], str] | None = None
) -> bool:
    cfg = settings.github
    if not cfg:
        return False
    item = claim(engine)
    if not item:
        return False
    project = next(
        (
            p
            for p in cfg.projects
            if p.id == item["project"]
            and p.installation == item["installation"]
            and p.name == item["repo"]
        ),
        None,
    )
    pulls: list[dict[str, Any]] = []
    failure = limit = None
    if project:
        try:
            pulls, limit = snapshot(
                http,
                project,
                signer() if signer else app_jwt(cfg.signing_app(project)),
                partial(unknown, engine, project.id),
            )
        except SyncFailure as exc:
            failure = exc
        except (
            httpx.HTTPError,
            jwt.PyJWTError,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ):
            failure = SyncFailure("provider_error")
    finish(engine, item, project, pulls, failure, settings.public_base_url, limit)
    return True


async def consume(engine: Engine, settings: Settings) -> None:
    with httpx.Client(timeout=10, trust_env=False) as http:
        while True:
            try:
                worked = await asyncio.to_thread(process_one, engine, settings, http)
            except SQLAlchemyError:
                worked = False
            await asyncio.sleep(0.25 if worked else 2)
