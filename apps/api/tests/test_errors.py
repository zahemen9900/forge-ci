import re
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from forge_ci.main import create_app
from pydantic import BaseModel, field_validator


class Payload(BaseModel, extra="forbid"):
    value: str

    @field_validator("value")
    @classmethod
    def invalid(cls, value):
        raise ValueError(value)


@pytest.fixture
def app():
    app = create_app()

    @app.post("/validate")
    def validate(payload: Payload):
        return payload

    @app.get("/fail")
    def fail():
        raise RuntimeError("SENTINEL /tmp/foo")

    return app


def test_envelopes(app, caplog):
    with TestClient(
        app, raise_server_exceptions=False, headers={"X-Request-ID": "req.1_2-3"}
    ) as client:
        assert client.get("/health/live").headers["x-request-id"] == "req.1_2-3"
        for r, status, code in [
            (client.get("/unknown"), 404, "not_found"),
            (client.post("/health/live"), 405, "method_not_allowed"),
            (
                client.post("/validate", json={"value": "SENTINEL", "SENTINEL": 2}),
                422,
                "validation_error",
            ),
            (client.get("/fail"), 500, "internal_error"),
        ]:
            assert r.status_code == status
            assert r.json()["error"]["code"] == code
            assert r.headers["x-request-id"] == r.json()["error"]["request_id"] == "req.1_2-3"
            if status == 405:
                assert "GET" in r.headers["allow"]
            for token in ["SENTINEL", "RuntimeError", "/tmp/foo"]:
                assert token not in r.text + caplog.text


@pytest.mark.parametrize("values", [[], ["bad id!"], ["a" * 129], ["a", "b"]])
def test_replace_bad_ids(app, values):
    with TestClient(app) as client:
        r = client.get("/health/live", headers=[("X-Request-ID", v) for v in values])
        assert re.fullmatch("[a-f0-9]{32}", r.headers["x-request-id"])


@pytest.mark.integration
def test_real_server_logs(app, capfd, caplog):
    from forge_ci.__main__ import server_config

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(server_config(app))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.02)
            url = f"http://127.0.0.1:{sock.getsockname()[1]}/fail?q=SENTINEL"
            r = httpx.get(url, trust_env=False)
            assert r.status_code == 500
        finally:
            server.should_exit = True
            thread.join(5)
        assert "SENTINEL" not in "".join(capfd.readouterr()) + caplog.text + r.text


def test_punctuation_in_http_status(app):
    from fastapi import HTTPException

    @app.get("/teapot")
    def teapot():
        raise HTTPException(418)

    with TestClient(app) as client:
        r = client.get("/teapot")
        assert r.status_code == 418
        assert r.json()["error"]["code"] == "im_a_teapot"
