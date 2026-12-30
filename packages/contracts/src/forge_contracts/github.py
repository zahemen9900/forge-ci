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


class PullLabel(BaseModel):
    name: str
    color: str


class PullCommit(BaseModel):
    sha: str
    message: str
    author: str
    author_name: str | None = None
    authored: int | None = None
    url: str


class PullFile(BaseModel):
    filename: str
    previous_filename: str | None = None
    status: str
    additions: int
    deletions: int
    changes: int
    patch: str | None = None
    patch_truncated: bool = False
    url: str | None = None


class PullComment(BaseModel):
    id: int
    author: str
    author_association: str | None = None
    body: str
    created: int
    updated: int | None = None
    url: str


class PullReview(BaseModel):
    id: int
    author: str
    state: str
    body: str
    submitted: int | None = None
    commit_sha: str | None = None
    url: str


class PullReviewComment(BaseModel):
    id: int
    in_reply_to: int | None = None
    review_id: int | None = None
    author: str
    body: str
    path: str
    line: int | None = None
    original_line: int | None = None
    start_line: int | None = None
    side: str = "RIGHT"
    diff_hunk: str = ""
    commit_sha: str | None = None
    created: int
    updated: int | None = None
    outdated: bool = False
    url: str


class PullJob(BaseModel):
    id: int
    run_id: int
    workflow: str
    name: str
    status: str
    conclusion: str | None = None
    runnable: bool
    sha: str
    created: int
    started: int | None = None
    completed: int | None = None
    worker: str | None = None
    url: str


class PullDetail(BaseModel):
    number: int
    title: str
    body: str = ""
    author: str
    state: Literal["open", "closed"]
    draft: bool = False
    head_sha: str
    base_sha: str
    ref: str
    base_ref: str = ""
    fork: bool = False
    created: int | None = None
    updated: int | None = None
    closed: int | None = None
    merged: int | None = None
    merged_by: str | None = None
    mergeable_state: str | None = None
    labels: list[PullLabel] = []
    assignees: list[str] = []
    requested_reviewers: list[str] = []
    additions: int = 0
    deletions: int = 0
    changed_files: int = 0
    commits_count: int = 0
    url: str
    simulated_lanes: list[str] = []
    runs: list[PullRun] = []
    jobs: list[PullJob] = []
    commits: list[PullCommit] = []
    commits_truncated: bool = False
    files: list[PullFile] = []
    files_truncated: bool = False
    comments: list[PullComment] = []
    comments_truncated: bool = False
    reviews: list[PullReview] = []
    review_comments: list[PullReviewComment] = []
    review_comments_truncated: bool = False
    github_available: bool = True
    github_error: str | None = None


class KeyRequest(BaseModel, extra="forbid"):
    scope: Scope


class KeyInfo(BaseModel):
    id: str
    scope: Scope
    expires: int


class IssuedKey(KeyInfo):
    token: str
