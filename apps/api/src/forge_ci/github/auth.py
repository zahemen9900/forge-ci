"""One-use browser-bound OAuth state and server-side credentials."""

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from forge_contracts.github import IssuedKey, KeyInfo, KeyRequest, Role, Scope, SessionInfo
from sqlalchemy import Connection, text

from .inbox import digest, label, positive
from .settings import GitHub, Project

router = APIRouter(prefix="/api/v1")
SESSION = "__Host-forge"
LOGIN = "__Host-forge-login"
KEYS = "/projects/{project_id}/credentials"


def config(request: Request) -> GitHub:
    cfg: GitHub | None = request.app.state.settings.github
    if not cfg:
        raise HTTPException(401)
    return cfg


def origin(request: Request) -> str:
    base = str(request.app.state.settings.public_base_url or "").rstrip("/")
    parts = urlsplit(base)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(503)
    return base


def audit(
    db: Connection, user: int, action: str, project: int | None = None, subject: str | None = None
) -> None:
    db.execute(
        text("""INSERT INTO audit(user_id,action,project,subject,created)
        VALUES(:uid,:action,:project,:subject,:now)"""),
        dict(uid=user, action=action, project=project, subject=subject, now=int(time.time())),
    )


@dataclass
class Actor:
    uid: int
    login: str
    csrf: str
    project: int | None = None
    installation: int | None = None
    scope: Scope | None = None

    def role(self, p: Project) -> Role | None:
        role = p.members.get(self.uid)
        if self.scope:
            if (
                self.project != p.id
                or self.installation != p.installation
                or role != "administrator"
            ):
                return None
            return "viewer" if self.scope == "read" else "maintainer"
        return role


def actor(request: Request, db: Connection) -> Actor:
    cfg = config(request)
    auth = request.headers.getlist("authorization")
    token = request.cookies.get(SESSION, "")
    if auth:
        if len(auth) != 1 or not auth[0].startswith("Bearer "):
            raise HTTPException(401)
        key = (
            db.execute(
                text("""SELECT * FROM credentials WHERE digest=:digest AND
            revoked IS NULL AND expires>:now"""),
                dict(digest=digest(auth[0][7:]), now=int(time.time())),
            )
            .mappings()
            .first()
        )
        if not key:
            raise HTTPException(401)
        who = Actor(key["user_id"], "", "", key["project"], key["installation"], key["scope"])
    else:
        session = (
            db.execute(
                text("""SELECT * FROM sessions WHERE digest=:digest
            AND expires>:now"""),
                dict(digest=digest(token), now=int(time.time())),
            )
            .mappings()
            .first()
        )
        if not session:
            raise HTTPException(401)
        who = Actor(session["user_id"], session["login"], digest("csrf:" + token))
        if request.method not in ("GET", "HEAD") and (
            request.headers.get("origin") != origin(request)
            or not hmac.compare_digest(
                who.csrf.encode(), request.headers.get("x-csrf-token", "").encode()
            )
        ):
            raise HTTPException(403)
    if not any(who.role(p) for p in cfg.projects):
        raise HTTPException(403)
    return who


def access(
    request: Request, db: Connection, project_id: int, permission: str = "read"
) -> tuple[Actor, Project]:
    who = actor(request, db)
    p = next((p for p in config(request).projects if p.id == project_id and who.role(p)), None)
    if not p:
        raise HTTPException(404)
    if permission == "admin" and who.role(p) != "administrator":
        raise HTTPException(403)
    if permission == "sync" and who.role(p) == "viewer":
        raise HTTPException(403)
    return who, p


@router.get("/auth/github")
def start(request: Request) -> RedirectResponse:
    cfg = config(request)
    if not cfg.client_id or not cfg.client_secret:
        raise HTTPException(503)
    callback = origin(request) + "/api/v1/auth/callback"
    state = secrets.token_urlsafe()
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    now = int(time.time())
    with request.app.state.engine.begin() as db:
        db.execute(text("DELETE FROM oauth_states WHERE expires<=:now"), {"now": now})
        db.execute(text("DELETE FROM sessions WHERE expires<=:now"), {"now": now})
        db.execute(
            text("INSERT INTO oauth_states VALUES (:state,:browser,:expires)"),
            dict(state=digest(state), browser=digest(verifier), expires=now + 600),
        )
    query = urlencode(
        dict(
            client_id=cfg.client_id,
            state=state,
            redirect_uri=callback,
            code_challenge=challenge,
            code_challenge_method="S256",
        )
    )
    response = RedirectResponse("https://github.com/login/oauth/authorize?" + query, 302)
    response.set_cookie(LOGIN, verifier, max_age=600, secure=True, httponly=True, samesite="lax")
    return response


@router.get("/auth/callback")
def callback(request: Request, state: str, code: str) -> RedirectResponse:
    cfg = config(request)
    verifier = request.cookies.get(LOGIN, "")
    if not verifier or not cfg.client_secret:
        raise HTTPException(403)
    with request.app.state.engine.begin() as db:
        if not db.execute(
            text("""DELETE FROM oauth_states WHERE digest=:state AND browser=:browser
            AND expires>:now"""),
            dict(state=digest(state), browser=digest(verifier), now=int(time.time())),
        ).rowcount:
            raise HTTPException(403)
    try:
        with httpx.Client(
            transport=getattr(request.app.state, "oauth_transport", None),
            trust_env=False,
            timeout=10,
        ) as http:
            result = (
                http.post(
                    "https://github.com/login/oauth/access_token",
                    headers={"Accept": "application/json"},
                    data=dict(
                        code=code,
                        client_id=cfg.client_id,
                        client_secret=cfg.client_secret.get_secret_value(),
                        code_verifier=verifier,
                        redirect_uri=origin(request) + "/api/v1/auth/callback",
                    ),
                )
                .raise_for_status()
                .json()
            )
            user = (
                http.get(
                    "https://api.github.com/user",
                    headers={"Authorization": "Bearer " + result["access_token"]},
                )
                .raise_for_status()
                .json()
            )
            uid = positive(user["id"])
            login = label(user["login"])
    except (ValueError, TypeError, KeyError, httpx.HTTPError) as exc:
        raise HTTPException(403) from exc
    if not any(uid in p.members for p in cfg.projects):
        raise HTTPException(403)
    token = secrets.token_urlsafe(48)
    with request.app.state.engine.begin() as db:
        db.execute(
            text("DELETE FROM sessions WHERE digest=:old"),
            {"old": digest(request.cookies.get(SESSION, ""))},
        )
        db.execute(
            text("INSERT INTO sessions VALUES (:digest,:user,:login,:expires)"),
            dict(digest=digest(token), user=uid, login=login, expires=int(time.time()) + 28800),
        )
        audit(db, uid, "login")
    response = RedirectResponse("/pulls", 303)
    response.delete_cookie(LOGIN, secure=True, httponly=True)
    response.set_cookie(SESSION, token, max_age=28800, secure=True, httponly=True, samesite="lax")
    return response


@router.get("/session")
def session_info(request: Request) -> SessionInfo:
    cfg = request.app.state.settings.github
    configured = bool(cfg and cfg.client_id and cfg.client_secret)
    if not cfg or SESSION not in request.cookies:
        return SessionInfo(configured=configured)
    try:
        with request.app.state.engine.connect() as db:
            who = actor(request, db)
    except HTTPException:
        return SessionInfo(configured=configured)
    return SessionInfo(
        configured=configured, login=who.login, csrf=who.csrf, cache_id=digest("cache:" + who.csrf)
    )


@router.post("/auth/logout", status_code=204)
def logout(request: Request) -> Response:
    with request.app.state.engine.begin() as db:
        who = actor(request, db)
        if who.scope:
            raise HTTPException(403)
        db.execute(
            text("DELETE FROM sessions WHERE digest=:d"), {"d": digest(request.cookies[SESSION])}
        )
        audit(db, who.uid, "logout")
    response = Response(status_code=204)
    response.delete_cookie(SESSION, secure=True, httponly=True)
    return response


def issue(db: Connection, user: int, p: Project, scope: Scope) -> IssuedKey:
    token = "forge_" + secrets.token_urlsafe(48)
    key = IssuedKey(id=uuid4().hex, token=token, scope=scope, expires=int(time.time()) + 30 * 86400)
    db.execute(
        text("""INSERT INTO credentials VALUES
        (:id,:digest,:uid,:project,:installation,:scope,:expires,NULL)"""),
        dict(
            id=key.id,
            digest=digest(token),
            uid=user,
            project=p.id,
            installation=p.installation,
            scope=scope,
            expires=key.expires,
        ),
    )
    audit(db, user, "issue", p.id, key.id)
    return key


@router.get(KEYS)
def list_keys(request: Request, project_id: int) -> list[KeyInfo]:
    with request.app.state.engine.connect() as db:
        access(request, db, project_id, "admin")
        return [
            KeyInfo.model_validate(row)
            for row in db.execute(
                text("""
            SELECT id,scope,expires FROM credentials WHERE project=:pid AND revoked IS NULL
            AND expires>:now"""),
                dict(pid=project_id, now=int(time.time())),
            ).mappings()
        ]


@router.post(KEYS, status_code=201)
def create_key(request: Request, project_id: int, body: KeyRequest) -> IssuedKey:
    with request.app.state.engine.begin() as db:
        who, p = access(request, db, project_id, "admin")
        return issue(db, who.uid, p, body.scope)


def revoke(db: Connection, who: Actor, p: Project, key_id: str) -> Scope:
    scope: Scope | None = db.scalar(
        text("""UPDATE credentials SET revoked=:now
        WHERE id=:key AND project=:pid AND revoked IS NULL RETURNING scope"""),
        dict(key=key_id, pid=p.id, now=int(time.time())),
    )
    if not scope:
        raise HTTPException(404)
    audit(db, who.uid, "revoke", p.id, key_id)
    return scope


@router.delete(KEYS + "/{key_id}", status_code=204)
def revoke_key(request: Request, project_id: int, key_id: str) -> Response:
    with request.app.state.engine.begin() as db:
        who, p = access(request, db, project_id, "admin")
        revoke(db, who, p, key_id)
    return Response(status_code=204)


@router.post(KEYS + "/{key_id}/rotate")
def rotate(request: Request, project_id: int, key_id: str) -> IssuedKey:
    with request.app.state.engine.begin() as db:
        who, p = access(request, db, project_id, "admin")
        return issue(db, who.uid, p, revoke(db, who, p, key_id))
