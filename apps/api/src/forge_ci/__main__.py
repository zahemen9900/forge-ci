import uvicorn
from fastapi import FastAPI

from .config import Settings
from .main import create_app


def server_config(app: FastAPI) -> uvicorn.Config:
    settings: Settings = app.state.settings
    return uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    uvicorn.Server(server_config(create_app())).run()
