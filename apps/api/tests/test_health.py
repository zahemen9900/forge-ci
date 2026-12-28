import threading

from fastapi.testclient import TestClient
from forge_ci.config import Settings
from forge_ci.main import create_app
from forge_contracts import FORGE_CI_VERSION


def test_live_and_ready(migrated_app):
    with TestClient(migrated_app[0]) as client:
        assert client.get("/health/live").json() == dict(
            status="ok", service="forge-ci", version=FORGE_CI_VERSION
        )
        r = client.get("/health/ready")
        assert r.status_code == 200
        assert r.json() == dict(
            status="ok", checks=[dict(name="database", status="ok", detail=None)]
        )


def test_unmigrated_and_invalid_parent(unmigrated_app):
    app, settings = unmigrated_app
    with TestClient(app) as client:
        for detail in ["migrations_not_applied", "database_unavailable"]:
            r = client.get("/health/ready")
            assert r.status_code == 503
            assert r.json() == dict(
                status="unavailable",
                checks=[dict(name="database", status="unavailable", detail=detail)],
            )
            settings.database_path.parent.touch()


def test_openapi_and_docs():
    for env in ["development", "production"]:
        with TestClient(create_app(Settings(environment=env))) as client:
            assert client.get("/docs").status_code == (200 if env == "development" else 404)
            paths = client.get("/api/v1/openapi.json").json()["paths"]
            assert "/health/live" in paths
            responses = paths["/health/ready"]["get"]["responses"]
            for code in ("200", "503"):
                ref = responses[code]["content"]["application/json"]["schema"]["$ref"]
                assert ref.endswith("ReadyHealthResponse")


def test_live_during_probe(monkeypatch, migrated_app):
    from forge_ci.api import health

    started = threading.Event()
    release = threading.Event()
    probe = health.check_database_ready

    def slow(engine):
        started.set()
        release.wait(4)
        return probe(engine)

    monkeypatch.setattr(health, "check_database_ready", slow)
    with TestClient(migrated_app[0]) as client:
        thread = threading.Thread(target=client.get, args=("/health/ready",))
        thread.start()
        try:
            assert started.wait(2)
            assert client.get("/health/live").status_code == 200
            assert thread.is_alive()
        finally:
            release.set()
            thread.join()


def test_dashboard_fixture_contract(unmigrated_app):
    import json
    from pathlib import Path

    from alembic import command
    from forge_ci.migrations import migration_config

    fixture = Path(__file__).resolve().parents[2] / "dashboard/src/api/health.fixture.json"
    with TestClient(unmigrated_app[0]) as client:
        schema = client.get("/api/v1/openapi.json").json()["components"]["schemas"]
        degraded = client.get("/health/ready").json()
        command.upgrade(migration_config(), "head")
        good = client.get("/health/ready").json()
        assert json.loads(fixture.read_text()) == {
            "good": good,
            "degraded": degraded,
            "schemas": {key: schema[key] for key in ["HealthCheck", "ReadyHealthResponse"]},
        }


def test_unresolvable_home_keeps_liveness():
    app = create_app(Settings(database_path="~forge-ci-missing-user/store.db"))
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        r = client.get("/health/ready")
        assert r.status_code == 503
        assert r.json()["checks"][0]["detail"] == "database_unavailable"
