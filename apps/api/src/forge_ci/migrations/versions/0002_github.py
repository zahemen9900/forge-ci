"""Private GitHub projects, delivery inbox, identities and credentials."""

from alembic import op

revision = "0002_github"
down_revision = "0001_baseline"


def upgrade() -> None:
    op.execute("""CREATE TABLE projects(
        id INTEGER PRIMARY KEY, installation INTEGER NOT NULL, name TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 0, generation INTEGER NOT NULL DEFAULT 0,
        synced INTEGER)""")
    op.execute("""CREATE TABLE receipts(
        id TEXT PRIMARY KEY, digest TEXT NOT NULL, received INTEGER NOT NULL)""")
    op.execute("""CREATE TABLE deliveries(
        seq INTEGER PRIMARY KEY, delivery TEXT NOT NULL REFERENCES receipts(id),
        project INTEGER NOT NULL REFERENCES projects(id), installation INTEGER NOT NULL,
        repo TEXT NOT NULL, event TEXT NOT NULL, action TEXT NOT NULL, number INTEGER,
        head_sha TEXT, base_sha TEXT, ref TEXT, executed_sha TEXT, pipeline_digest TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
        due INTEGER NOT NULL DEFAULT 0, failure TEXT, UNIQUE(delivery,project))""")
    op.execute("CREATE INDEX pending ON deliveries(status,due,seq)")
    op.execute("""CREATE TABLE pulls(
        project INTEGER NOT NULL REFERENCES projects(id),number INTEGER NOT NULL,
        title TEXT NOT NULL,author TEXT NOT NULL, state TEXT NOT NULL, draft INTEGER NOT NULL,
        head_sha TEXT NOT NULL,base_sha TEXT NOT NULL,ref TEXT NOT NULL, fork INTEGER NOT NULL,
        PRIMARY KEY(project,number))""")
    op.execute("""CREATE TABLE previews(
        delivery_seq INTEGER NOT NULL REFERENCES deliveries(seq),lane TEXT NOT NULL,
        payload TEXT NOT NULL,PRIMARY KEY(delivery_seq,lane))""")
    op.execute("""CREATE TABLE oauth_states(
        digest TEXT PRIMARY KEY, browser TEXT NOT NULL, expires INTEGER NOT NULL)""")
    op.execute("""CREATE TABLE sessions(
        digest TEXT PRIMARY KEY, user_id INTEGER NOT NULL, login TEXT NOT NULL,
        expires INTEGER NOT NULL)""")
    op.execute("""CREATE TABLE credentials(
        id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL,
        project INTEGER NOT NULL,installation INTEGER NOT NULL,scope TEXT NOT NULL,
        expires INTEGER NOT NULL,revoked INTEGER)""")
    op.execute("""CREATE TABLE audit(
        id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,action TEXT NOT NULL,
        project INTEGER,subject TEXT,created INTEGER NOT NULL)""")


def downgrade() -> None:
    for table in (
        "audit",
        "credentials",
        "sessions",
        "oauth_states",
        "previews",
        "pulls",
        "deliveries",
        "receipts",
        "projects",
    ):
        op.drop_table(table)
