import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from forge_contracts import API_PREFIX, FORGE_CI_VERSION
from starlette.exceptions import HTTPException

from .api.errors import error_response
from .api.health import router
from .api.middleware import RequestIdMiddleware
from .config import Settings
from .database.engine import create_db_engine, create_session_factory
from .github import auth, inbox, projects
from .github.sync import consume
from .scheduler import api, evidence, worker


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = create_db_engine(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        task = (
            asyncio.create_task(consume(engine, settings))
            if settings.github and settings.github.private_key
            else None
        )
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            engine.dispose()

    app = FastAPI(
        title="Forge CI",
        version=FORGE_CI_VERSION,
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=None if settings.environment == "production" else "/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.add_middleware(RequestIdMiddleware)
    for exc in (RequestValidationError, HTTPException, Exception):
        app.add_exception_handler(exc, error_response)
    app.include_router(router)
    app.include_router(inbox.router)
    app.include_router(auth.router)
    app.include_router(projects.router)
    app.include_router(api.router)
    app.include_router(worker.router)
    app.include_router(evidence.router)
    return app
