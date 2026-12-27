from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel, extra="forbid"):
    code: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    message: str = Field(min_length=1, max_length=500)
    request_id: str = Field(min_length=1, max_length=128)
    details: list[dict[str, Any]] | None = None


class ErrorResponse(BaseModel, extra="forbid"):
    error: ErrorDetail
