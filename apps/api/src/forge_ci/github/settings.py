from pathlib import Path
from typing import Self

from forge_contracts.github import Role
from pydantic import BaseModel, Field, PositiveInt, SecretStr, model_validator


class Project(BaseModel, extra="forbid"):
    id: PositiveInt
    name: str = Field(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$")
    installation: PositiveInt
    app_id: PositiveInt | None = None
    # Owner of the repository when it was enabled. Checked again before each job.
    account: PositiveInt | None = None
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


class Approval(BaseModel, extra="forbid"):
    """An account the administrator chose. A new installation needs a new approval."""

    account: PositiveInt
    login: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")
    installation: PositiveInt


class SigningApp(BaseModel, extra="forbid"):
    app_id: PositiveInt
    private_key: Path | None = None
    account: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{1,64}$")
    # The name above can change on GitHub. Older versions did not save this number.
    account_id: PositiveInt | None = None
    install_url: str | None = Field(
        default=None, pattern=r"^https://github[.]com/apps/[A-Za-z0-9_-]+/installations/new$"
    )
    client_id: str | None = None
    client_secret: SecretStr | None = None
    # A list marks an app that anyone can install. Only the accounts in it are used.
    approved: list[Approval] | None = None


class GitHub(SigningApp):
    additional_apps: list[SigningApp] = Field(default_factory=list)
    webhook_secret: SecretStr = Field(min_length=32)
    projects: list[Project]
    owner: PositiveInt | None = None
    owner_login: str = Field(default="owner", pattern="^[A-Za-z0-9-]{1,64}$")

    @model_validator(mode="after")
    def unique(self) -> Self:
        ids = {self.app_id} | {app.app_id for app in self.additional_apps}
        if len(ids) != 1 + len(self.additional_apps) or any(
            p.app_id and p.app_id not in ids for p in self.projects
        ):
            raise ValueError("Duplicate or unknown GitHub App")
        if len({p.id for p in self.projects}) != len(self.projects):
            raise ValueError("duplicate project")
        for p in self.projects:
            approved = self.signing_app(p).approved
            if approved is not None and (p.account, p.installation) not in {
                (a.account, a.installation) for a in approved
            }:
                raise ValueError("Repository on an account that was not approved")
        return self

    @property
    def apps(self) -> list[SigningApp]:
        return [self, *self.additional_apps]

    def signing_app(self, project: Project) -> SigningApp:
        if project.app_id in (None, self.app_id):
            return self
        return next(a for a in self.additional_apps if a.app_id == project.app_id)
