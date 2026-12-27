from pathlib import Path

import pytest
from forge_ci.config import Settings
from pydantic import ValidationError


def test_settings_defaults():
    cfg = Settings(_env_file=None)
    assert cfg.model_dump() == dict(
        environment="development",
        host="127.0.0.1",
        port=8420,
        log_level="INFO",
        database_path=Path("var/forge-ci/forge-ci.db"),
        public_base_url=None,
    )
    assert cfg.database_url == f"sqlite+pysqlite:///{cfg.database_path.resolve()}"


def test_settings_env_overrides(monkeypatch):
    values = dict(
        environment="production",
        host="0.0.0.0",
        port=9100,
        database_path=Path("/tmp/forge-ci-test.db"),
        log_level="DEBUG",
        public_base_url="https://ci.example.test",
    )
    for key, value in values.items():
        monkeypatch.setenv("FORGE_CI_" + key.upper(), str(value))
    assert Settings(_env_file=None).model_dump() == values


@pytest.mark.parametrize(
    "key,value", [("PORT", "70000"), ("PORT", "0"), ("ENVIRONMENT", "staging")]
)
def test_invalid_settings(monkeypatch, key, value):
    monkeypatch.setenv("FORGE_CI_" + key, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_database_url_targets_exact_file(tmp_path):
    import sqlite3

    from sqlalchemy import create_engine

    target = tmp_path / "file %?#.db"
    engine = create_engine(Settings(database_path=target).database_url)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE probe(value INT)")
        assert target.exists()
        connection = sqlite3.connect(target)
        try:
            assert connection.execute("SELECT * FROM probe").fetchall() == []
        finally:
            connection.close()
    finally:
        engine.dispose()
