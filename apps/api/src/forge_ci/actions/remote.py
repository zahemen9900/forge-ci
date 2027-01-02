"""Workers on other servers. Only the owner's commands on the host change this list."""

import time
from typing import Annotated

from forge_contracts.jobs import Contract, Digest, Registration
from pydantic import Field
from sqlalchemy import Connection, Engine, text

from forge_ci.scheduler.state import Row, rows, transaction

from .config import ActionsWorker

# The worker on the main server. The installer writes the same name.
PRIMARY = "vps"
Name = Annotated[str, Field(pattern="^[a-z0-9][a-z0-9-]{0,31}$")]
UNSEEN = Registration(capabilities=[], ready=False, free_mb=0, reason="ok").model_dump_json()


class Taken(ValueError):
    """A message for the owner about a name or a server that is already in use."""


class Remote(Contract):
    id: Name
    token_digest: Digest


def add(engine: Engine, worker: Remote) -> None:
    """Add a worker, or replace the token of one with the same name."""
    now = int(time.time())
    with transaction(engine) as db:
        old = rows(db, "SELECT token_digest FROM remote_workers WHERE id=:id", id=worker.id)
        # Workers that were set up by hand can have any name.
        if worker.id == PRIMARY or (
            not old and rows(db, "SELECT 1 FROM workers WHERE id=:id", id=worker.id)
        ):
            raise Taken(f"Another worker is already called {worker.id}. Choose a different name.")
        same = rows(
            db,
            "SELECT id FROM remote_workers WHERE token_digest=:d AND id!=:id",
            d=worker.token_digest,
            id=worker.id,
        )
        if same:
            raise Taken(f"This server is already connected as {same[0]['id']}.")
        db.execute(
            text("""INSERT INTO remote_workers VALUES(:id,:token_digest,:now)
            ON CONFLICT(id) DO UPDATE SET token_digest=:token_digest"""),
            worker.model_dump() | dict(now=now),
        )
        # Listed at once, so the dashboard can show that it is being set up.
        db.execute(
            text("""INSERT INTO workers(id,project,last_seen,info) VALUES(:id,0,0,:info)
            ON CONFLICT(id) DO NOTHING"""),
            dict(id=worker.id, info=UNSEEN),
        )
        if old and old[0]["token_digest"] != worker.token_digest:
            # Another server took this name. What the old one reported is not true for it.
            db.execute(
                text("UPDATE workers SET last_seen=0,info=:info,measured=NULL WHERE id=:id"),
                dict(id=worker.id, info=UNSEEN),
            )
            db.execute(text("DELETE FROM cache_usage WHERE worker=:id"), dict(id=worker.id))


def remove(engine: Engine, name: str) -> bool:
    with transaction(engine) as db:
        if not db.execute(text("DELETE FROM remote_workers WHERE id=:id"), dict(id=name)).rowcount:
            return False
        if rows(db, "SELECT 1 FROM workers WHERE id=:id AND preferred=1", id=name):
            db.execute(
                text("UPDATE workers SET preferred=1 WHERE id=:id AND project=0"), dict(id=PRIMARY)
            )
        db.execute(text("DELETE FROM workers WHERE id=:id AND project=0"), dict(id=name))
        db.execute(text("DELETE FROM cache_usage WHERE worker=:id"), dict(id=name))
        # Ending its runner lets the poller delete it on GitHub.
        db.execute(
            text("""UPDATE runners SET ended=:now,status='infrastructure_error'
            WHERE worker=:id AND ended IS NULL"""),
            dict(now=int(time.time()), id=name),
        )
    return True


def names(db: Connection) -> set[str]:
    return {r["id"] for r in rows(db, "SELECT id FROM remote_workers")}


def find(db: Connection, digest: str) -> ActionsWorker | None:
    # Looking up a digest reveals nothing useful through timing.
    found = rows(db, "SELECT id,token_digest FROM remote_workers WHERE token_digest=:d", d=digest)
    return ActionsWorker(**found[0]) if found else None


def listing(engine: Engine) -> list[Row]:
    now = time.time()
    with engine.connect() as db:
        found = rows(
            db,
            """SELECT remote_workers.id,mode,last_seen FROM remote_workers
            JOIN workers ON workers.id=remote_workers.id ORDER BY added,remote_workers.id""",
        )
    return [dict(r, online=r["last_seen"] > now - 30) for r in found]
