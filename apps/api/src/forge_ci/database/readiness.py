from dataclasses import dataclass
from pathlib import Path

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from forge_ci.migrations import MIGRATIONS


@dataclass(frozen=True)
class DatabaseReadiness:
    ok: bool
    detail: str


history_missing = DatabaseReadiness(False, "migration_history_unavailable")
pending = DatabaseReadiness(False, "migrations_not_applied")
unavailable = DatabaseReadiness(False, "database_unavailable")


def check_database_ready(engine: Engine, migrations_dir: Path | None = None) -> DatabaseReadiness:
    try:
        heads = set(ScriptDirectory(str(migrations_dir or MIGRATIONS)).get_heads())
    except (CommandError, OSError, ImportError, SyntaxError, KeyError):
        return history_missing
    if not heads:
        return history_missing
    try:
        with engine.connect() as conn:
            if set(MigrationContext.configure(conn).get_current_heads()) != heads:
                return pending
            if conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() != "wal":
                return unavailable
    except FileNotFoundError:
        return pending
    except (OSError, SQLAlchemyError):
        return unavailable
    return DatabaseReadiness(True, "ok")
