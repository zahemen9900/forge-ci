import os

import pytest


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("FORGE_CI_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def unmigrated_app(tmp_path, monkeypatch):
    from forge_ci.config import Settings
    from forge_ci.main import create_app

    monkeypatch.setenv("FORGE_CI_DATABASE_PATH", str(tmp_path / "data" / "test.db"))
    settings = Settings(_env_file=None)
    return create_app(settings), settings


@pytest.fixture
def migrated_app(unmigrated_app):
    from alembic import command
    from forge_ci.migrations import migration_config

    command.upgrade(migration_config(), "head")
    return unmigrated_app


@pytest.fixture(autouse=True)
def no_built_dashboard(monkeypatch, tmp_path):
    """Results must not depend on whether `make dashboard` ran."""
    monkeypatch.setattr("forge_ci.dashboard.STATIC", tmp_path / "no-dashboard")
