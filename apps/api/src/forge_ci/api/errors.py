import logging
from http import HTTPStatus

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from forge_contracts import ErrorDetail, ErrorResponse
from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, JSONResponse, Response

from ..connection import setup_screen
from ..dashboard import HEADERS

logger = logging.getLogger("uvicorn.error")


async def error_response(request: Request, exc: Exception) -> Response:
    request_id = request.state.request_id
    headers = {}
    details = None
    status = 500
    if isinstance(exc, HTTPException):
        status = exc.status_code
        headers = {
            k: v
            for k, v in (exc.headers or {}).items()
            if k.lower() in {"allow", "retry-after", "www-authenticate"}
        }
    if isinstance(exc, RequestValidationError):
        status = 422
        # Error locations may contain user-provided keys. Keep only the transport.
        details = []
        for err in exc.errors()[:20]:
            loc = err.get("loc") or ()
            source = (
                loc[0]
                if loc and loc[0] in ("body", "query", "header", "path", "cookie")
                else "request"
            )
            details.append(dict(loc=[source], msg="Invalid value", type="invalid_value"))
    if status >= 500:
        logger.error("Request failed", extra={"request_id": request_id})
    message = HTTPStatus(status).phrase if status in HTTPStatus else "HTTP error"
    code = {
        404: "not_found",
        405: "method_not_allowed",
        422: "validation_error",
        500: "internal_error",
    }.get(status, HTTPStatus(status).name.lower() if status in HTTPStatus else "http_error")
    if status == 500:
        message = "Internal server error"
    # Only browser navigation to sign-in endpoints gets HTML. Never reflect
    # query parameters, OAuth errors, tokens or exception strings into the page.
    if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
        path = request.url.path
        if path in {"/api/v1/auth/local", "/api/v1/auth/callback", "/api/v1/auth/github"}:
            if path == "/api/v1/auth/local":
                content = (
                    "<h1>Sign-in link unavailable</h1>"
                    "<p>Run <code>forge open</code> on your computer for a new link. "
                    "Each link works only once.</p>"
                )
            else:
                content = (
                    "<h1>GitHub sign-in didn't finish</h1>"
                    "<p>Check that your account has access to this Forge CI installation.</p>"
                    '<a href="/api/v1/auth/github">Try signing in again</a>'
                )
            return HTMLResponse(
                setup_screen(content), status_code=status, headers=HEADERS | headers
            )
    body = ErrorResponse(
        error=ErrorDetail(code=code, message=message, request_id=request_id, details=details)
    )
    return JSONResponse(
        body.model_dump(), status_code=status, headers={**headers, "X-Request-ID": request_id}
    )
