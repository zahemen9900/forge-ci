import sqlite3

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from forge_ci.config import Settings


def create_db_engine(settings: Settings, *, provision: bool = False) -> Engine:
    path = settings.database_path.expanduser().absolute()
    if provision:
        path.parent.mkdir(parents=True, exist_ok=True)

    def connect() -> sqlite3.Connection:
        # Escape URI delimiters in literal filenames. Only migrations can create files.
        if not provision:
            path.stat()
        uri = path.as_uri() + ("?mode=rwc" if provision else "?mode=rw")
        db = sqlite3.connect(uri, uri=True, check_same_thread=False)
        try:
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("PRAGMA foreign_keys=ON")
            if provision and db.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
                raise sqlite3.OperationalError("WAL unavailable")
            return db
        except sqlite3.Error:
            db.close()
            raise

    return create_engine("sqlite+pysqlite://", creator=connect, poolclass=NullPool)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)
