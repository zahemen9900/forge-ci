from pathlib import Path
from typing import Self

from forge_contracts.github import Role
from pydantic import BaseModel, Field, PositiveInt, SecretStr, model_validator


class Project(BaseModel, extra="forbid"):
    id: PositiveInt
    name: str = Field(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$")
    installation: PositiveInt
    app_id: PositiveInt | None = None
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


class SigningApp(BaseModel, extra="forbid"):
    app_id: PositiveInt
    private_key: Path | None = None
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{1,64}$")
    install_url: str | None = Field(
        default=None, pattern=r"^https://github[.]com/apps/[A-Za-z0-9_-]+/installations/new$"
    )


class GitHub(SigningApp):
    additional_apps: list[SigningApp] = Field(default_factory=list)
    webhook_secret: SecretStr = Field(min_length=32)
    projects: list[Project]
    client_id: str | None = None
    owner: PositiveInt | None = None
    owner_login: str = Field(default="owner", pattern="^[A-Za-z0-9-]{1,64}$")
    client_secret: SecretStr | None = None

    @model_validator(mode="after")
    def unique(self) -> Self:
        ids = {self.app_id} | {app.app_id for app in self.additional_apps}
        if len(ids) != 1 + len(self.additional_apps) or any(
            p.app_id and p.app_id not in ids for p in self.projects
        ):
            raise ValueError("Duplicate or unknown GitHub App")
        if len({p.id for p in self.projects}) != len(self.projects):
            raise ValueError("duplicate project")
        return self

    def signing_app(self, project: Project) -> SigningApp:
        if project.app_id in (None, self.app_id):
            return self
        return next(a for a in self.additional_apps if a.app_id == project.app_id)
