"""Let one server take the next job when several are free."""

from alembic import op

revision = "0009_preferred_worker"
down_revision = "0008_pull_runs"


def upgrade() -> None:
    op.execute("ALTER TABLE workers ADD COLUMN preferred INTEGER NOT NULL DEFAULT 0")
    # The main server, under the name that the installer gives it.
    op.execute("UPDATE workers SET preferred=1 WHERE id='vps' AND project=0")


def downgrade() -> None:
    op.execute("ALTER TABLE workers DROP COLUMN preferred")
