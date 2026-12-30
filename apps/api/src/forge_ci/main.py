import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import httpx
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from forge_contracts import API_PREFIX, FORGE_CI_VERSION
from starlette.exceptions import HTTPException

from . import dashboard
from .actions import api as actions_api
from .actions.provider import GitHubActions
from .actions.state import watch
from .api.errors import error_response
from .api.health import router
from .api.middleware import RequestIdMiddleware
from .api.server import router as server_router
from .config import Settings
from .database.engine import create_db_engine, create_session_factory
from .github import auth, inbox, projects
from .github.provider import app_jwt
from .github.pulls import GitHubPulls
from .github.sync import consume
from .scheduler import api, evidence, worker


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = create_db_engine(settings)

    async def poll_actions(app: FastAPI, wake: asyncio.Event) -> None:
        github, actions = settings.github, settings.actions
        if not github or not actions:
            return
        # Separate clients keep the poller and worker requests independent.
        with httpx.Client(timeout=15, trust_env=False) as http:
            api = GitHubActions(http, lambda p: app_jwt(github.signing_app(p)))
            while True:
                wake.clear()
                delay, failures = await asyncio.to_thread(watch, engine, github, actions, api)
                app.state.actions_failures = failures
                with suppress(TimeoutError):
                    await asyncio.wait_for(wake.wait(), timeout=delay)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        tasks = []
        client = httpx.Client(timeout=15, trust_env=False)
        github = settings.github
        if github and github.private_key:
            tasks.append(asyncio.create_task(consume(engine, settings)))
            app.state.pulls_api = GitHubPulls(client, lambda p: app_jwt(github.signing_app(p)))
            if settings.actions:
                wake = asyncio.Event()
                loop = asyncio.get_running_loop()

                def wake_actions(delay: float = 0.0) -> None:
                    if delay > 0:
                        loop.call_soon_threadsafe(loop.call_later, delay, wake.set)
                    else:
                        loop.call_soon_threadsafe(wake.set)

                app.state.wake_actions = wake_actions
                app.state.actions_api = GitHubActions(
                    client, lambda p: app_jwt(github.signing_app(p))
                )
                tasks.append(asyncio.create_task(poll_actions(app, wake)))
        try:
            yield
        finally:
            app.state.wake_actions = lambda delay=0.0: None
            for task in tasks:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            client.close()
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
    app.state.actions_api = None
    app.state.pulls_api = None
    app.state.actions_failures = {}
    app.state.wake_actions = lambda delay=0.0: None
    app.state.session_factory = create_session_factory(engine)
    app.add_middleware(RequestIdMiddleware)
    for exc in (RequestValidationError, HTTPException, Exception):
        app.add_exception_handler(exc, error_response)
    app.include_router(router)
    app.include_router(server_router)
    app.include_router(inbox.router)
    app.include_router(auth.router)
    app.include_router(projects.router)
    app.include_router(api.router)
    app.include_router(worker.router)
    app.include_router(evidence.router)
    app.include_router(actions_api.router)
    dashboard.install(app)
    return app
