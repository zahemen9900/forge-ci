"""Remember which pull request a job ran for, and how that pull request ended."""

from alembic import op

revision = "0008_pull_runs"
down_revision = "0007_remote_workers"


def upgrade() -> None:
    # Null until GitHub was asked about a closed one.
    op.execute("ALTER TABLE pulls ADD COLUMN closed INTEGER")
    op.execute("ALTER TABLE pulls ADD COLUMN merged INTEGER")
    op.execute("ALTER TABLE actions_jobs ADD COLUMN pull INTEGER")
    # The last three find the job that a rerun replaced.
    op.execute("CREATE INDEX actions_pull ON actions_jobs(project,pull,run_id,name,created)")
    # GitHub no longer tells for earlier jobs. Their branch does, if only one used it.
    same = """FROM pulls p WHERE p.project=actions_jobs.project
      AND p.ref=actions_jobs.branch AND p.fork=0"""
    op.execute(f"""UPDATE actions_jobs SET pull=(SELECT number {same})
      WHERE event='pull_request' AND runnable=1 AND (SELECT count(*) {same})=1""")


def downgrade() -> None:
    op.execute("DROP INDEX actions_pull")
    op.execute("ALTER TABLE actions_jobs DROP COLUMN pull")
    op.execute("ALTER TABLE pulls DROP COLUMN merged")
    op.execute("ALTER TABLE pulls DROP COLUMN closed")
