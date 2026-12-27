import re
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .errors import error_response


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        values = Headers(scope=scope).getlist("x-request-id")
        valid = len(values) == 1 and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", values[0])
        request_id = values[0] if valid else uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = False

        async def respond(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
                if scope["path"].startswith("/api/"):
                    MutableHeaders(scope=message)["Cache-Control"] = "private, no-store"
                    MutableHeaders(scope=message)["Referrer-Policy"] = "no-referrer"
            await send(message)

        try:
            await self.app(scope, receive, respond)
        except Exception as exc:
            # Starlette's outer fallback re-raises to the server logger.
            if started:
                raise RuntimeError("Response interrupted") from None
            response = await error_response(Request(scope), exc)
            await response(scope, receive, respond)
