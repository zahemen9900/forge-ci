"""What each repository uses on the workers, as they measured it."""

from alembic import op

revision = "0006_usage"
down_revision = "0005_worker_concurrency"


def upgrade() -> None:
    # Nothing ever wrote to this table.
    op.drop_table("cache_entries")
    op.execute("""CREATE TABLE cache_usage(
      worker TEXT NOT NULL, project INTEGER NOT NULL, size INTEGER NOT NULL,
      PRIMARY KEY(worker,project))""")
    # Null means not measured, for example by an older worker. That is not zero.
    op.execute("ALTER TABLE workers ADD COLUMN measured INTEGER")
    op.execute("ALTER TABLE runners ADD COLUMN received INTEGER")
    op.execute("ALTER TABLE runners ADD COLUMN sent INTEGER")


def downgrade() -> None:
    op.execute("ALTER TABLE runners DROP COLUMN sent")
    op.execute("ALTER TABLE runners DROP COLUMN received")
    op.execute("ALTER TABLE workers DROP COLUMN measured")
    op.drop_table("cache_usage")
    op.execute("""CREATE TABLE cache_entries(
      id TEXT PRIMARY KEY,project INTEGER NOT NULL,sha256 TEXT NOT NULL,
      size INTEGER NOT NULL,last_used INTEGER NOT NULL)""")
