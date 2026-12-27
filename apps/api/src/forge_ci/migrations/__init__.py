from pathlib import Path

from alembic.config import Config

MIGRATIONS = Path(__file__).parent


def migration_config() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS).replace("%", "%%"))
    return cfg
