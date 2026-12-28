import os
import sqlite3

import pytest
from alembic import command
from forge_ci.config import Settings
from forge_ci.database.engine import create_db_engine, create_session_factory
from forge_ci.database.readiness import DatabaseReadiness, check_database_ready
from forge_ci.migrations import migration_config
from sqlalchemy import text

pytestmark = pytest.mark.integration


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "nested" / "file %?#.db"
    monkeypatch.setenv("FORGE_CI_DATABASE_PATH", str(path))
    engine = create_db_engine(Settings())
    yield path, engine
    engine.dispose()


def test_only_migration_creates_parent_and_database(db):
    path, engine = db
    for _ in range(2):
        assert check_database_ready(engine) == DatabaseReadiness(False, "migrations_not_applied")
        assert not path.parent.exists()
    command.upgrade(migration_config(), "head")
    assert path.is_file()
    for _ in range(2):
        assert check_database_ready(engine).ok
    path.unlink()
    assert not check_database_ready(engine).ok
    assert not path.exists()


def test_pragmas_and_session(db):
    _, engine = db
    command.upgrade(migration_config(), "head")
    with create_session_factory(engine)() as session:
        assert session.execute(text("SELECT 1")).scalar_one() == 1
        for name, expected in [
            ("journal_mode", "wal"),
            ("busy_timeout", 5000),
            ("foreign_keys", 1),
        ]:
            assert session.execute(text("PRAGMA " + name)).scalar_one() == expected


def test_migrations_upgrade_and_downgrade(db, tmp_path):
    path, engine = db
    path.parent.mkdir()
    sqlite3.connect(path).close()
    assert check_database_ready(engine).detail == "migrations_not_applied"
    assert path.stat().st_size == 0
    cfg = migration_config()
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0005_worker_concurrency"
        )
    assert check_database_ready(engine) == DatabaseReadiness(True, "ok")
    assert check_database_ready(engine, tmp_path).detail == "migration_history_unavailable"
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "old.py").write_text("revision='0005_worker_concurrency'\ndown_revision=None")
    (versions / "new.py").write_text("revision='next'\ndown_revision='0005_worker_concurrency'")
    assert check_database_ready(engine, tmp_path).detail == "migrations_not_applied"
    command.downgrade(cfg, "base")
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT count(*) FROM alembic_version")) == 0
        assert check_database_ready(engine).detail == "migrations_not_applied"
        conn.execute(text("INSERT INTO alembic_version VALUES ('unknown')"))
    assert check_database_ready(engine).detail == "migrations_not_applied"


def test_non_wal_database(db):
    path, engine = db
    command.upgrade(migration_config(), "head")
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA journal_mode=delete").fetchone() == ("delete",)
    assert check_database_ready(engine).detail == "database_unavailable"
    assert conn.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    conn.close()


@pytest.mark.skipif(os.getuid() == 0, reason="root bypasses mode")
def test_unavailable(db):
    path, _ = db
    command.upgrade(migration_config(), "head")
    path.parent.chmod(0o500)
    try:
        assert check_database_ready(create_db_engine(Settings())).detail == "database_unavailable"
    finally:
        path.parent.chmod(0o700)


def test_invalid_parent(db):
    path, engine = db
    path.parent.touch()
    assert check_database_ready(engine).detail == "database_unavailable"
