"""Allow one active Actions runner per worker instead of one globally."""

from alembic import op

revision = "0005_worker_concurrency"
down_revision = "0004_actions"


def upgrade() -> None:
    op.execute("DROP INDEX one_runner")
    op.execute("CREATE UNIQUE INDEX one_runner_per_worker ON runners(worker) WHERE ended IS NULL")


def downgrade() -> None:
    op.execute("DROP INDEX one_runner_per_worker")
    op.execute("CREATE UNIQUE INDEX one_runner ON runners((1)) WHERE ended IS NULL")
