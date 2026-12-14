from fastapi import FastAPI

from switchyard import __version__
from switchyard.api import health
from switchyard.config import Settings


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="Switchyard", version=__version__)
    app.state.settings = settings
    app.include_router(health.router)
    return app
