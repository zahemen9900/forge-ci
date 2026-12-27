from pathlib import Path
from typing import Self

from forge_contracts.github import Role
from pydantic import BaseModel, Field, PositiveInt, SecretStr, model_validator


class Project(BaseModel, extra="forbid"):
    id: PositiveInt
    name: str = Field(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$")
    installation: PositiveInt
    members: dict[PositiveInt, Role]
    lanes: list[str] = Field(
        default_factory=lambda: ["Integration preview"], min_length=1, max_length=32
    )

    @model_validator(mode="after")
    def validate_lanes(self) -> Self:
        if len(set(self.lanes)) != len(self.lanes) or any(
            not lane or lane != lane.strip() or len(lane) > 80 for lane in self.lanes
        ):
            raise ValueError("Expected unique nonblank lane names without surrounding whitespace")
        return self


class GitHub(BaseModel, extra="forbid"):
    app_id: PositiveInt
    webhook_secret: SecretStr = Field(min_length=32)
    projects: list[Project] = Field(min_length=1)
    private_key: Path | None = None
    client_id: str | None = None
    owner: PositiveInt | None = None
    owner_login: str = Field(default="owner", pattern="^[A-Za-z0-9-]{1,64}$")
    client_secret: SecretStr | None = None

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({p.id for p in self.projects}) != len(self.projects):
            raise ValueError("duplicate project")
        return self
