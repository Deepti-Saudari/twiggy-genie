"""Health check endpoint for Render / load-balancer readiness probes (T13)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.db import get_db
from backend.app.models import Dish, Restaurant

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health_check(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Verify database connectivity and return non-sensitive service metadata."""
    try:
        db.execute(text("SELECT 1"))
        restaurant_count = int(db.scalar(select(func.count(Restaurant.id))) or 0)
        dish_count = int(db.scalar(select(func.count(Dish.id))) or 0)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error_code": "DATABASE_UNAVAILABLE",
                "message": "Database connectivity check failed.",
            },
        ) from exc

    return {
        "status": "ok",
        "app_env": settings.app_env,
        "database_backend": "sqlite" if settings.is_sqlite else "postgresql",
        "llm_provider": settings.llm_provider,
        "catalog": {
            "restaurants": restaurant_count,
            "dishes": dish_count,
        },
        "mcp_endpoint": "/mcp",
    }
