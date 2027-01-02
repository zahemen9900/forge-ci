"""Reviewable pipeline declarations and wire contracts."""

from __future__ import annotations

import hashlib
import json
import re
from itertools import product
from math import prod
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

SOURCE_LIMIT = 128 << 20
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]
Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Commit = Annotated[str, Field(pattern="^[a-f0-9]{40}$")]
Variable = Annotated[str, Field(pattern="^[A-Z_][A-Z0-9_]{0,63}$")]
Scalar = Annotated[str, Field(max_length=512, pattern=r"^[^\x00\r\n]*$")]
Relative = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9_@.+-]+(/[A-Za-z0-9_@.+-]+)*$", max_length=240)
]
End = Literal["succeeded", "failed", "infrastructure_error", "timed_out", "canceled"]
State = Literal[
    "blocked",
    "pending",
    "queued",
    "leased",
    "running",
    "succeeded",
    "failed",
    "infrastructure_error",
    "timed_out",
    "canceled",
    "skipped",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


def relative(path: str) -> bool:
    return all(part not in (".", "..", ".git") for part in path.split("/"))


class Step(Contract):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    run: Annotated[str, Field(min_length=1, max_length=8192)]
    cwd: Relative = "."

    @model_validator(mode="after")
    def safe(self) -> Self:
        if (self.cwd != "." and not relative(self.cwd)) or "\x00" in self.run:
            raise ValueError("invalid step")
        return self


class Job(Contract):
    id: Id
    name: Annotated[str, Field(min_length=1, max_length=100)]
    image: Annotated[
        str, Field(pattern=r"^[a-z0-9][a-z0-9._:/-]*@sha256:[a-f0-9]{64}$", max_length=320)
    ]
    steps: list[Step] = Field(min_length=1, max_length=50)
    env: dict[Variable, Scalar] = Field(default_factory=dict, max_length=48)
    capabilities: list[Id] = Field(default_factory=lambda: ["linux"], max_length=16)
    artifacts: list[Relative] = Field(default_factory=list, max_length=16)
    junit: list[Relative] = Field(default_factory=list, max_length=8)
    outputs: dict[Id, Literal["integer", "boolean", "string"]] = Field(
        default_factory=dict, max_length=16
    )
    cpu: float = Field(default=1.5, gt=0, le=2)
    memory_mb: int = Field(default=3072, ge=32, le=4096)
    storage_mb: int = Field(default=512, ge=16, le=4096)
    timeout: int = Field(default=1200, ge=1, le=2400)
    network: Literal["none", "internet"] = "none"
    needs: list[Id] = Field(default_factory=list)
    matrix: dict[Variable, list[Scalar]] = Field(default_factory=dict, max_length=8)

    @model_validator(mode="after")
    def safe(self) -> Self:
        paths = self.artifacts + self.junit
        if len(set(paths)) != len(paths) or not all(map(relative, paths)):
            raise ValueError("unsafe or duplicate artifacts")
        if len({s.name for s in self.steps}) != len(self.steps):
            raise ValueError("duplicate step")
        if set(self.env) & set(self.matrix) or any(
            not v or len(set(v)) != len(v) for v in self.matrix.values()
        ):
            raise ValueError("invalid matrix")
        for key in self.env.keys() | self.matrix.keys():
            if re.search("TOKEN|PASSWORD|SECRET|PRIVATE_KEY|ACCESS_KEY|API_KEY|^DOCKER_", key):
                raise ValueError("sensitive environment names forbidden")
        return self


class Pipeline(Contract):
    id: Id
    name: str = Field(min_length=1, max_length=100)
    version: int = Field(ge=1)
    jobs: list[Job] = Field(min_length=1, max_length=64)
    approval: bool = False
    branches: list[Scalar] = Field(default_factory=lambda: ["*"], min_length=1)
    concurrency: Id | None = None
    cancel_superseded: bool = True
    triggers: list[Literal["manual", "pull_request", "push", "schedule"]] = Field(
        default=["manual"]
    )
    schedule_utc: Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")] | None = None

    @model_validator(mode="after")
    def dag(self) -> Self:
        remaining = {j.id: set(j.needs) for j in self.jobs}
        if (
            len(remaining) != len(self.jobs)
            or sum(prod(len(v) for v in j.matrix.values()) for j in self.jobs) > 64
        ):
            raise ValueError("duplicate jobs or too many combinations")
        while remaining:
            ready = {key for key, deps in remaining.items() if not deps}
            if not ready:
                raise ValueError("cyclic or missing dependency")
            remaining = {key: deps - ready for key, deps in remaining.items() if key not in ready}
        if ("schedule" in self.triggers) != (self.schedule_utc is not None):
            raise ValueError("schedule trigger requires UTC time")
        names: set[str] = set()
        for job in self.expand():
            Job.model_validate(job.model_dump())
            if job.name in names:
                raise ValueError("duplicate display name")
            names.add(job.name)
        return self

    @property
    def digest(self) -> str:
        data = json.dumps(self.model_dump(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(data.encode()).hexdigest()

    def expand(self) -> list[Job]:
        expanded = []
        for job in self.jobs:
            keys = sorted(job.matrix)
            for values in product(*(job.matrix[k] for k in keys)):
                env = dict(zip(keys, values, strict=True))
                suffix = ", ".join(f"{k}={v}" for k, v in env.items())
                expanded.append(
                    job.model_copy(
                        update={
                            "env": job.env | env,
                            "matrix": {},
                            "name": f"{job.name} ({suffix})" if suffix else job.name,
                        }
                    )
                )
        return expanded


class Approval(Contract):
    sha: Commit
    pipeline_digest: Digest


class Trigger(Approval):
    number: int = Field(gt=0, lt=2**63)
    pipeline: Id


class Registration(Contract):
    capabilities: list[Id] = Field(max_length=32)
    ready: bool
    free_mb: int = Field(ge=0, lt=2**63)
    # Workers up to 0.1.10 say "pressure" for memory, disk and busy.
    reason: Literal["ok", "ready", "memory", "disk", "busy", "pressure", "containment", "runtime"]


class RunnerGrant(Contract):
    """A one-job GitHub runner. The configuration is secret and never stored."""

    id: Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
    project: int = Field(gt=0, lt=2**63)
    timeout: int = Field(ge=60, le=21600)
    config: Annotated[str, Field(pattern=r"^[A-Za-z0-9+/=_-]+$", max_length=65536, repr=False)]


class RunnerPoll(Contract):
    mode: Literal["active", "paused", "draining"]
    runner: RunnerGrant | None = None


class RunnerResult(Contract):
    status: End


# No single cache or job gets near this. It keeps sums far inside SQLite's integers.
Bytes = Annotated[int, Field(ge=0, lt=2**48)]


class CacheSize(Contract):
    project: int = Field(gt=0, lt=2**63)
    size: Bytes


class RunnerTraffic(Contract):
    id: Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
    received: Bytes
    sent: Bytes


class UsageReport(Contract):
    """Sent apart from polling, so an older API that refuses it still hands out jobs."""

    # Every cache on this worker, so a missing one was removed. Null means not measured.
    # A list that is too long would block every report, so allow more than a disk can hold.
    caches: list[CacheSize] | None = Field(default=None, max_length=100_000)
    runners: list[RunnerTraffic] = Field(default_factory=list, max_length=100)


class StepResult(Contract):
    name: str = Field(max_length=80)
    status: End
    exit_code: int | None = Field(ge=-65536, le=65536)


class Result(Contract):
    status: End
    steps: list[StepResult] = Field(max_length=50)
    outputs: dict[Id, str | int | bool] = Field(default_factory=dict, max_length=16)


class Log(Contract):
    seq: int = Field(ge=1, le=1000000)
    step: str = Field(max_length=80)
    text: str = Field(max_length=8192)


class Upload(Contract):
    path: Relative
    data: str = Field(max_length=5592408)

    @model_validator(mode="after")
    def safe(self) -> Self:
        if not relative(self.path):
            raise ValueError("unsafe path")
        return self


class AttemptView(Contract):
    id: str
    status: State
    worker: str
    started: int
    ended: int | None
    steps: list[StepResult]


class JobView(Contract):
    id: str
    name: str
    status: State
    cpu: float
    memory_mb: int
    needs: list[str]
    attempts: list[AttemptView]


class RunView(Trigger):
    id: str
    project_id: int
    status: State
    created: int
    jobs: list[JobView]
