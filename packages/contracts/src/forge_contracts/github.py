from typing import Literal

from pydantic import BaseModel

Role = Literal["viewer", "maintainer", "administrator"]


class Receipt(BaseModel, extra="forbid"):
    duplicate: bool


Scope = Literal["read", "sync"]


class SessionInfo(BaseModel):
    configured: bool
    github: bool = False
    login: str | None = None
    csrf: str | None = None
    cache_id: str | None = None


class ProjectInfo(BaseModel):
    id: int
    name: str
    role: Role
    active: bool
    has_runs: bool
    synced: int | None
    sync_status: str | None
    failure: str | None


class RunState(BaseModel):
    status: str
    conclusion: str | None
    runnable: bool


class PullRun(BaseModel):
    """One Actions run. `states` holds the different states among its jobs."""

    id: int
    workflow: str
    sha: str
    created: int
    completed: int | None
    states: list[RunState]


class PullInfo(BaseModel):
    number: int
    title: str
    author: str
    state: Literal["open", "closed"]
    draft: bool
    head_sha: str
    base_sha: str
    ref: str
    fork: bool
    executed_sha: None = None
    simulated_lanes: list[str]
    # Null while open, and for a closed one until GitHub has been asked.
    closed: int | None = None
    merged: int | None = None
    runs: list[PullRun] = []


class KeyRequest(BaseModel, extra="forbid"):
    scope: Scope


class KeyInfo(BaseModel):
    id: str
    scope: Scope
    expires: int


class IssuedKey(KeyInfo):
    token: str
