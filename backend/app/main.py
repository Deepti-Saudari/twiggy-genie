"""FastAPI application entrypoint for Twiggy Genie (API + Streamable HTTP MCP at /mcp)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.routing import Route

from backend.app.config import get_settings
from backend.app.db import ensure_canonical_allergens, init_db
from backend.app.middleware import SecurityHeadersMiddleware, SimpleRateLimitMiddleware
from backend.app.routers.auth import router as auth_router
from backend.app.routers.cart import router as cart_router
from backend.app.routers.catalog import router as catalog_router
from backend.app.routers.chat import router as chat_router
from backend.app.routers.health import router as health_router
from backend.app.routers.orders import router as orders_router
from backend.app.routers.profile import router as profile_router
from backend.app.routers.suggestions import router as suggestions_router
from mcp_server.client import BackendAPIClient
from mcp_server.server import build_protected_mcp_endpoint, create_mcp_server


def create_app(*, enable_mcp: bool = True) -> FastAPI:
    """Construct and configure the FastAPI application with mounted ``/mcp``."""
    settings = get_settings()
    mcp_client: BackendAPIClient | None = None
    mcp_server = None

    if enable_mcp:
        mcp_client = BackendAPIClient(
            settings.backend_base_url,
            timeout_seconds=settings.mcp_backend_timeout_seconds,
        )
        mcp_server = create_mcp_server(
            mcp_client,
            allowed_hosts=settings.mcp_allowed_hosts_list,
            allowed_origins=settings.cors_origins_list,
        )

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        if settings.app_env != "test":
            init_db()
            ensure_canonical_allergens()
        if mcp_server is not None and mcp_client is not None:
            try:
                async with mcp_server.session_manager.run():
                    yield
            finally:
                await mcp_client.aclose()
        else:
            yield

    application = FastAPI(
        title="Twiggy Genie API",
        version="0.1.0",
        lifespan=_lifespan,
    )
    # Starlette executes middleware in reverse add order (last added = outermost).
    # Keep CORSMiddleware outermost so 429/error responses still carry CORS headers.
    application.add_middleware(
        SimpleRateLimitMiddleware,
        eval_token_per_min=settings.eval_token_rate_limit_per_min,
        auth_per_min=settings.auth_rate_limit_per_min,
        chat_per_min=settings.chat_rate_limit_per_min,
        mcp_per_min=settings.mcp_rate_limit_per_min,
        enabled=settings.rate_limit_enabled,
    )
    application.add_middleware(
        SecurityHeadersMiddleware,
        hsts=settings.app_env == "production",
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(profile_router)
    application.include_router(catalog_router)
    application.include_router(cart_router)
    application.include_router(orders_router)
    application.include_router(chat_router)
    application.include_router(suggestions_router)

    if mcp_server is not None and mcp_client is not None:
        protected_mcp = build_protected_mcp_endpoint(mcp_server, mcp_client)
        # Mount exact /mcp route (no 307 redirect to /mcp/) supporting Streamable HTTP methods.
        application.router.routes.append(
            Route(
                "/mcp",
                endpoint=protected_mcp,
                methods=["GET", "POST", "DELETE", "OPTIONS"],
            )
        )

    return application


app = create_app()
