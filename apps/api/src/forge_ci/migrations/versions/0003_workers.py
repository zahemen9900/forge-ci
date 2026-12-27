"""Bound attempts and immutable execution inputs."""

from alembic import op

revision = "0003_workers"
down_revision = "0002_github"


def upgrade() -> None:
    op.execute("""CREATE TABLE runs(
      id TEXT PRIMARY KEY, project INTEGER NOT NULL REFERENCES projects(id),
      installation INTEGER NOT NULL, repo TEXT NOT NULL, number INTEGER NOT NULL,
      sha TEXT NOT NULL, source_digest TEXT NOT NULL, pipeline TEXT NOT NULL,
      pipeline_digest TEXT NOT NULL, definition TEXT NOT NULL, group_id TEXT NOT NULL,
      status TEXT NOT NULL, created INTEGER NOT NULL, request_key TEXT UNIQUE)""")
    op.execute("""CREATE TABLE jobs(
      id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
      spec TEXT NOT NULL,status TEXT NOT NULL)""")
    op.execute("CREATE INDEX jobs_run ON jobs(run_id)")
    op.execute("""CREATE TABLE dependencies(
      job TEXT REFERENCES jobs(id), prerequisite TEXT REFERENCES jobs(id),
      PRIMARY KEY(job,prerequisite))""")
    op.execute("""CREATE TABLE workers(
      id TEXT PRIMARY KEY, project INTEGER NOT NULL,mode TEXT NOT NULL DEFAULT 'active',
      last_seen INTEGER NOT NULL, info TEXT NOT NULL)""")
    op.execute("""CREATE TABLE attempts(
      id TEXT PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(id), worker TEXT NOT NULL,
      status TEXT NOT NULL,started INTEGER NOT NULL,expires INTEGER NOT NULL,
      deadline INTEGER NOT NULL,ended INTEGER, result TEXT,steps TEXT DEFAULT '[]',
      outputs TEXT, truncated INTEGER NOT NULL DEFAULT 0)""")
    op.execute("CREATE INDEX attempts_job ON attempts(job)")
    op.execute("""CREATE UNIQUE INDEX one_active ON attempts((1))
                  WHERE status IN ('leased','running')""")
    op.execute("""CREATE TABLE evidence(
      id TEXT PRIMARY KEY,attempt TEXT NOT NULL REFERENCES attempts(id),category TEXT NOT NULL,
      path TEXT NOT NULL,seq INTEGER,step TEXT,created INTEGER NOT NULL,size INTEGER NOT NULL,
      sha256 TEXT NOT NULL,junit TEXT,UNIQUE(attempt,category,path))""")
    op.execute("""CREATE TABLE cache_entries(
      id TEXT PRIMARY KEY,project INTEGER NOT NULL,sha256 TEXT NOT NULL,
      size INTEGER NOT NULL,last_used INTEGER NOT NULL)""")


def downgrade() -> None:
    for table in (
        "cache_entries",
        "evidence",
        "attempts",
        "workers",
        "dependencies",
        "jobs",
        "runs",
    ):
        op.drop_table(table)
