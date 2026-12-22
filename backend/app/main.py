"""FastAPI application entrypoint for Twiggy Genie (T04 scope: auth & profiles)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.config import get_settings
from backend.app.db import init_db
from backend.app.routers.auth import router as auth_router
from backend.app.routers.cart import router as cart_router
from backend.app.routers.catalog import router as catalog_router
from backend.app.routers.orders import router as orders_router
from backend.app.routers.profile import router as profile_router


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    settings = get_settings()
    if settings.app_env != "test":
        init_db()
    yield


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    settings = get_settings()
    application = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        lifespan=_lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(auth_router)
    application.include_router(profile_router)
    application.include_router(catalog_router)
    application.include_router(cart_router)
    application.include_router(orders_router)
    return application


app = create_app()
