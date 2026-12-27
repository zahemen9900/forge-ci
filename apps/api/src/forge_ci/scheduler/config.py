from pathlib import Path
from typing import Self

from forge_contracts.jobs import Commit, Contract, Digest, Id, Pipeline
from pydantic import Field, PositiveInt, model_validator


class Snapshot(Contract):
    path: Path
    digest: Digest


class Catalog(Contract):
    id: PositiveInt
    installation: PositiveInt
    sources: dict[Commit, Snapshot]
    pipelines: list[Pipeline]

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({p.id for p in self.pipelines}) != len(self.pipelines):
            raise ValueError("duplicate pipeline")
        return self


class Worker(Contract):
    id: Id
    project: PositiveInt
    token_digest: Digest


class Scheduler(Contract):
    root: Path
    projects: list[Catalog]
    workers: list[Worker]
    logs_bytes: PositiveInt = Field(default=1 << 30, le=1 << 30)
    artifacts_bytes: PositiveInt = Field(default=4 << 30, le=4 << 30)
    cache_bytes: PositiveInt = Field(default=8 << 30, le=8 << 30)

    @model_validator(mode="after")
    def check(self) -> Self:
        ids = {p.id for p in self.projects}
        if (
            not self.root.is_absolute()
            or len(ids) != len(self.projects)
            or any(w.project not in ids for w in self.workers)
            or len({w.id for w in self.workers}) != len(self.workers)
            or len({w.token_digest for w in self.workers}) != len(self.workers)
        ):
            raise ValueError("invalid worker registration or storage root")
        return self
