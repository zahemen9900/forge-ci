from typing import Self

from forge_contracts.jobs import Contract, Digest, Id
from pydantic import Field, model_validator


class ActionsWorker(Contract):
    id: Id
    token_digest: Digest


class Actions(Contract):
    """Serve GitHub Actions jobs from every configured private repository."""

    label: str = Field(default="forge", pattern="^[a-z0-9][a-z0-9_-]{0,63}$")
    workers: list[ActionsWorker] = Field(min_length=1, max_length=16)
    timeout: int = Field(default=7200, ge=60, le=21600)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({w.id for w in self.workers}) != len(self.workers) or len(
            {w.token_digest for w in self.workers}
        ) != len(self.workers):
            raise ValueError("duplicate worker")
        return self

    @property
    def labels(self) -> list[str]:
        return ["self-hosted", "linux", "x64", self.label]
