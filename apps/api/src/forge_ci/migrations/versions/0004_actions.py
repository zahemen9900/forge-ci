"""GitHub Actions jobs, one-use runners and local sign-in."""

from alembic import op

revision = "0004_actions"
down_revision = "0003_workers"


def upgrade() -> None:
    op.execute("""CREATE TABLE actions_jobs(
      id INTEGER PRIMARY KEY, project INTEGER NOT NULL REFERENCES projects(id),
      run_id INTEGER NOT NULL, workflow TEXT NOT NULL, name TEXT NOT NULL, branch TEXT NOT NULL,
      sha TEXT NOT NULL, event TEXT NOT NULL, url TEXT NOT NULL, status TEXT NOT NULL,
      conclusion TEXT, runnable INTEGER NOT NULL, runner TEXT, created INTEGER NOT NULL,
      started INTEGER, completed INTEGER, seen INTEGER NOT NULL)""")
    op.execute("CREATE INDEX actions_open ON actions_jobs(project,status)")
    op.execute("""CREATE TABLE runners(
      id TEXT PRIMARY KEY, project INTEGER NOT NULL REFERENCES projects(id),
      worker TEXT NOT NULL, github_id INTEGER, status TEXT NOT NULL, job INTEGER,
      started INTEGER NOT NULL, expires INTEGER NOT NULL, deadline INTEGER NOT NULL,
      ended INTEGER, stop INTEGER NOT NULL DEFAULT 0, cleaned INTEGER NOT NULL DEFAULT 0)""")
    op.execute("CREATE UNIQUE INDEX one_runner ON runners((1)) WHERE ended IS NULL")
    # A null origin means the configured public HTTPS origin.
    op.execute("ALTER TABLE sessions ADD COLUMN origin TEXT")
    op.execute("""CREATE TABLE login_links(
      digest TEXT PRIMARY KEY, user_id INTEGER NOT NULL, login TEXT NOT NULL,
      expires INTEGER NOT NULL)""")


def downgrade() -> None:
    op.drop_table("login_links")
    op.execute("ALTER TABLE sessions DROP COLUMN origin")
    op.drop_table("runners")
    op.drop_table("actions_jobs")
