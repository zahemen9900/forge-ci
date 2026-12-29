"""Access checks live in each handler, so call every route to prove none was forgotten."""

import re

import pytest
from fastapi.routing import APIRoute
from forge_ci.actions.config import Actions
from test_github import client as client
from test_scheduler import forge as forge

PUBLIC = {
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("GET", "/api/v1/session"),
    ("GET", "/api/v1/auth/github"),
    ("GET", "/api/v1/auth/callback"),
    ("GET", "/api/v1/auth/local"),
    ("GET", "/{path:path}"),
}
VALUES = dict(job_id="5", project_id="11", number="1", action="cancel", key_id="a" * 32)
QUERY = dict(project_id=11, attempt_id="b" * 32)
WORKER = dict(capabilities=["linux"], ready=True, free_mb=1, reason="ok")
BODIES = {
    "/credentials": dict(scope="read"),
    "/runs": dict(sha="a" * 40, pipeline_digest="a" * 64, number=1, pipeline="ci"),
    "/approve": dict(sha="a" * 40, pipeline_digest="a" * 64),
    "/v1/heartbeat": WORKER,
    "/register": WORKER,
    "/poll": WORKER,
    "/usage": {},
    "/finish": dict(status="failed", steps=[]),
    "/runners/{rid}/finish": dict(status="failed"),
    "/logs": dict(seq=1, step="a", text="a"),
    "/artifacts": dict(path="a", data="YQ=="),
}


def walk(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from walk(route.original_router.routes)


@pytest.mark.parametrize("token", [None, "forge_" + "x" * 64])
def test_every_route_refuses_strangers(forge, token):
    worker = dict(id="vps", token_digest="0" * 64)
    forge.app.state.settings.actions = Actions(workers=[worker])
    headers = {"Authorization": "Bearer " + token} if token else {}
    seen = set()
    for route in walk(forge.app.routes):
        path = route.path.replace("{worker}/{action}", "{worker}/pause")
        path = re.sub(r"{(\w+)(:\w+)?}", lambda m: VALUES.get(m[1], "b" * 32), path)
        for method in route.methods:
            seen.add((method, route.path))
            if (method, route.path) in PUBLIC:
                continue
            suffix = max((k for k in BODIES if route.path.endswith(k)), key=len, default="")
            answer = forge.request(
                method, path, headers=headers, params=QUERY, json=BODIES.get(suffix)
            )
            # These find the record before its project. Unknown random IDs give 404.
            lookup = re.match(r"/api/v1/(runs|jobs|artifacts)/", route.path)
            allowed = (401, 403, 404) if lookup else (401, 403)
            assert answer.status_code in allowed, (method, route.path, answer.text)
    assert PUBLIC - {("GET", "/{path:path}")} <= seen and len(seen) > 35
