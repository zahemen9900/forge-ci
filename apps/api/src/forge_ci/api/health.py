from fastapi import APIRouter, Request, Response
from forge_contracts import (
    ErrorResponse,
    HealthCheck,
    HealthStatus,
    LiveHealthResponse,
    ReadyHealthResponse,
)

from forge_ci.database.readiness import check_database_ready

router = APIRouter(responses={500: {"model": ErrorResponse}})


@router.get("/health/live")
async def live() -> LiveHealthResponse:
    return LiveHealthResponse()


@router.get("/health/ready", responses={503: {"model": ReadyHealthResponse}})
def ready(request: Request, response: Response) -> ReadyHealthResponse:
    result = check_database_ready(request.app.state.engine)
    status: HealthStatus = "ok" if result.ok else "unavailable"
    response.status_code = 200 if result.ok else 503
    response.headers["Cache-Control"] = "no-store"
    check = HealthCheck(name="database", status=status, detail=None if result.ok else result.detail)
    return ReadyHealthResponse(status=status, checks=[check])
