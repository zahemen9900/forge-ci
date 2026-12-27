from alembic import context

from forge_ci.config import Settings
from forge_ci.database.base import Base
from forge_ci.database.engine import create_db_engine

engine = create_db_engine(Settings(), provision=True)
with engine.connect() as conn:
    context.configure(connection=conn, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
