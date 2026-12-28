"""Validate original bytes before parsing. Retain only event identities."""

import hashlib
import hmac
import json
import re
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from forge_contracts.github import Receipt
from sqlalchemy import Connection, Engine, text
from starlette.concurrency import run_in_threadpool

from .settings import GitHub, Project

router = APIRouter()
LIMIT = 2 * 1024 * 1024
ACTIONS = {
    "pull_request": {
        "opened",
        "reopened",
        "synchronize",
        "ready_for_review",
        "closed",
        "converted_to_draft",
    },
    "installation": {"created", "deleted", "suspend", "unsuspend"},
    "installation_repositories": {"added", "removed"},
    "check_run": {"rerequested"},
    "push": {""},
    "workflow_job": {"queued", "completed"},
}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def positive(value: Any) -> int:
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError
    return int(value)


def sha(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{40}", value):
        raise ValueError
    return value


def label(value: Any) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= 1024:
        raise ValueError
    value.encode()
    return value


def identity(data: dict[str, Any], event: str, config: GitHub) -> dict[str, Any]:
    if event == "pull_request":
        pr = data["pull_request"]
        if pr["number"] != data["number"] or pr["base"]["repo"]["id"] != data["repository"]["id"]:
            raise ValueError
        return dict(
            number=positive(pr["number"]),
            head_sha=sha(pr["head"]["sha"]),
            base_sha=sha(pr["base"]["sha"]),
            ref=label(pr["head"]["ref"]),
        )
    if event == "push":
        ref = label(data["ref"])
        if not ref.startswith(("refs/heads/", "refs/tags/")):
            raise ValueError
        return dict(head_sha=sha(data["after"]), ref=ref)
    if event == "check_run":
        check = data["check_run"]
        if check["app"]["id"] != config.app_id:
            raise HTTPException(403)
        return dict(head_sha=sha(check["head_sha"]))
    return {}


def enqueue(
    db: Connection,
    delivery: str,
    checksum: str,
    projects: list[Project],
    event: str,
    action: str,
    fields: dict[str, Any],
) -> Receipt:
    inserted = db.execute(
        text("""INSERT INTO receipts VALUES (:id,:digest,:now)
        ON CONFLICT DO NOTHING"""),
        dict(id=delivery, digest=checksum, now=int(time.time())),
    )
    if not inserted.rowcount:
        if (
            db.scalar(text("SELECT digest FROM receipts WHERE id=:id"), {"id": delivery})
            != checksum
        ):
            raise HTTPException(409)
        return Receipt(duplicate=True)
    disabled = action in {"deleted", "removed", "suspend"}
    for project in projects:
        params = dict(
            project=project.id,
            installation=project.installation,
            repo=project.name,
            event=event,
            delivery=delivery,
            action=action,
            number=None,
            head_sha=None,
            base_sha=None,
            ref=None,
            pipeline_digest=digest(json.dumps(project.lanes)),
            disabled=disabled,
            status="removed" if disabled else "pending",
        )
        params.update(fields)
        db.execute(
            text("""INSERT INTO projects(id,installation,name)
            VALUES(:project,:installation,:repo) ON CONFLICT(id) DO UPDATE SET
            generation=generation+1,active=0,installation=:installation,name=:repo
            WHERE :disabled OR installation!=:installation OR name!=:repo"""),
            params,
        )
        if disabled:
            db.execute(
                text("""UPDATE deliveries SET status='removed'
              WHERE project=:project AND status IN ('pending','processing')"""),
                params,
            )
        db.execute(
            text("""INSERT INTO deliveries(delivery,project,installation,repo,event,action,
            number,head_sha,base_sha,ref,pipeline_digest,status)
            VALUES(:delivery,:project,:installation,:repo,:event,:action,:number,
            :head_sha,:base_sha,:ref,:pipeline_digest,:status)"""),
            params,
        )
    return Receipt(duplicate=False)


def ingest(
    engine: Engine,
    cfg: GitHub,
    event: str,
    delivery: str,
    body: bytes,
    wake: Callable[[float], None] | None = None,
) -> Receipt | Response:
    if event not in ACTIONS:
        return Response(status_code=204)
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError
        action = data.get("action", "")
        if action not in ACTIONS[event]:
            return Response(status_code=204)
        installation = positive(data["installation"]["id"])
        projects = [
            p
            for p in cfg.projects
            if p.installation == installation and p.app_id in (None, cfg.app_id)
        ]
        if event != "installation":
            repos = (
                data["repositories_" + action]
                if event == "installation_repositories"
                else [data["repository"]]
            )
            names = {positive(repo["id"]): repo["full_name"] for repo in repos}
            # Removal must still take effect after a transfer or rename.
            projects = [
                p
                for p in projects
                if p.id in names and (action == "removed" or names[p.id] == p.name)
            ]
        if not projects:
            raise HTTPException(403)
        if event == "workflow_job":
            if wake:
                wake(0.0)
            return Response(status_code=204)
        fields = identity(data, event, cfg)
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise HTTPException(400) from exc
    checksum = hashlib.sha256(event.encode() + b"\0" + body).hexdigest()
    with engine.begin() as db:
        return enqueue(db, delivery, checksum, projects, event, action, fields)


@router.post("/webhooks/github", status_code=202, response_model=Receipt)
async def github_webhook(request: Request) -> Receipt | Response:
    cfg: GitHub | None = request.app.state.settings.github
    if not cfg:
        raise HTTPException(503)
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > LIMIT:
            raise HTTPException(413)
        buf.extend(chunk)
    expected = (
        "sha256=" + hmac.digest(cfg.webhook_secret.get_secret_value().encode(), buf, "sha256").hex()
    )
    signatures = request.headers.getlist("x-hub-signature-256")
    if len(signatures) != 1 or not hmac.compare_digest(expected.encode(), signatures[0].encode()):
        raise HTTPException(401)
    deliveries = request.headers.getlist("x-github-delivery")
    events = request.headers.getlist("x-github-event")
    if (
        len(events) != 1
        or len(deliveries) != 1
        or not re.fullmatch("[a-zA-Z0-9-]{1,100}", deliveries[0])
    ):
        raise HTTPException(400)
    return await run_in_threadpool(
        ingest,
        request.app.state.engine,
        cfg,
        events[0],
        deliveries[0],
        bytes(buf),
        request.app.state.wake_actions,
    )
