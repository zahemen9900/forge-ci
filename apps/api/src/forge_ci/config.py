from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

from .actions.config import Actions
from .github.settings import GitHub
from .scheduler.config import Scheduler


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FORGE_CI_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    environment: Literal["development", "test", "production"] = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8420, ge=1, le=65535)
    database_path: Path = Path("var/forge-ci/forge-ci.db")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    public_base_url: str | None = None
    github: GitHub | None = Field(default=None, exclude=True)
    scheduler: Scheduler | None = Field(default=None, exclude=True)
    actions: Actions | None = Field(default=None, exclude=True)

    @cached_property
    def resolved_database_path(self) -> Path:
        try:
            return self.database_path.expanduser().resolve()
        except (RuntimeError, ValueError) as exc:
            raise OSError("Cannot resolve database path") from exc

    @property
    def database_url(self) -> str:
        return URL.create(
            "sqlite+pysqlite", database=str(self.resolved_database_path)
        ).render_as_string()
