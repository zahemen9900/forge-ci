"""Remember workers on other servers, so adding one needs no restart."""

from alembic import op

revision = "0007_remote_workers"
down_revision = "0005_worker_concurrency"


def upgrade() -> None:
    op.execute("""CREATE TABLE remote_workers(
      id TEXT PRIMARY KEY, token_digest TEXT NOT NULL UNIQUE, added INTEGER NOT NULL)""")


def downgrade() -> None:
    op.execute("DROP TABLE remote_workers")
