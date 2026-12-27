from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from .constants import FORGE_CI_VERSION, SERVICE_NAME

HealthStatus = Literal["ok", "unavailable"]


class HealthCheck(BaseModel, extra="forbid"):
    name: str = Field(min_length=1, max_length=64)
    status: HealthStatus
    detail: str | None = Field(None, max_length=200)


class LiveHealthResponse(BaseModel, extra="forbid"):
    status: Literal["ok"] = "ok"
    service: str = SERVICE_NAME
    version: str = FORGE_CI_VERSION


class ReadyHealthResponse(BaseModel, extra="forbid"):
    status: HealthStatus
    checks: list[HealthCheck]

    @model_validator(mode="after")
    def validate_checks(self) -> Self:
        names = {c.name for c in self.checks}
        if "database" not in names or len(names) != len(self.checks):
            raise ValueError("Expected unique checks including database")
        if (self.status == "ok") != all(c.status == "ok" for c in self.checks):
            raise ValueError("Inconsistent aggregate status")
        return self
