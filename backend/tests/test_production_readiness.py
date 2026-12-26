"""Unit tests for T13 production readiness and dataset setup helpers."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.db import build_engine, create_session_factory, get_db, init_db
from backend.app.main import create_app
from backend.app.seed import seed_database
from scripts.setup_dataset import _safe_extract_zip, verify_dataset_dir

DATASET_DIR = Path("twiggy_genie_v1")


def test_production_rejects_sqlite_by_default():
    with pytest.raises(ValueError, match="APP_ENV=production requires PostgreSQL"):
        Settings(_env_file=None, app_env="production", database_url="sqlite:///./twiggy.db")

    allowed = Settings(
        _env_file=None,
        app_env="production",
        database_url="sqlite:///./twiggy.db",
        allow_sqlite_in_production=True,
    )
    assert allowed.is_sqlite is True

    pg = Settings(
        _env_file=None,
        app_env="production",
        database_url="postgresql://user:pass@db.internal:5432/twiggy",
    )
    assert pg.database_url.startswith("postgresql+psycopg://")
    assert pg.is_sqlite is False


def test_render_external_hostname_in_mcp_allowed_hosts():
    settings = Settings(
        _env_file=None,
        render_external_hostname="twiggy-genie.onrender.com",
        mcp_allowed_hosts="custom.example.com",
    )
    hosts = settings.mcp_allowed_hosts_list
    assert "twiggy-genie.onrender.com" in hosts
    assert "twiggy-genie.onrender.com:*" in hosts
    assert "custom.example.com" in hosts


def test_production_loopback_tracks_render_port_and_strips_cors_slash(monkeypatch):
    monkeypatch.setenv("PORT", "10000")
    settings = Settings(
        _env_file=None,
        app_env="production",
        database_url="postgresql://user:pass@db.internal:5432/twiggy",
        cors_origins="https://twiggy-genie.vercel.app/, http://localhost:3000/ ",
    )
    assert settings.backend_base_url == "http://127.0.0.1:10000"
    assert settings.mcp_endpoint_url == "http://127.0.0.1:10000/mcp"
    assert settings.cors_origins_list == [
        "https://twiggy-genie.vercel.app",
        "http://localhost:3000",
    ]

    explicit = Settings(
        _env_file=None,
        app_env="production",
        database_url="postgresql://user:pass@db.internal:5432/twiggy",
        backend_base_url="https://custom.onrender.com",
    )
    assert explicit.backend_base_url == "https://custom.onrender.com"


def test_health_endpoint_reports_seeded_catalog(tmp_path: Path):
    db_file = tmp_path / "health.db"
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)
    seed_database(DATASET_DIR, session_factory=factory)

    app = create_app(enable_mcp=False)

    def override_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            res = client.get("/api/health")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "ok"
        assert body["database_backend"] == "sqlite"
        assert body["catalog"] == {"restaurants": 120, "dishes": 3000}
        assert body["mcp_endpoint"] == "/mcp"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_verify_dataset_dir_and_zip_traversal_blocked(tmp_path: Path):
    stats = verify_dataset_dir(DATASET_DIR)
    assert stats == {"files": 6, "restaurants": 120, "dishes": 3000, "intents": 40}

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", "nope")
    with pytest.raises(ValueError, match="Unsafe archive entry"):
        _safe_extract_zip(evil_zip, tmp_path / "dest")


def test_rate_limit_client_ip_ignores_spoofed_left_forwarded_hops():
    from backend.app.middleware import client_ip_from_scope

    def scope(headers):
        return {"type": "http", "headers": [(k.encode(), v.encode()) for k, v in headers], "client": ("10.0.0.9", 1234)}

    # Left-most X-Forwarded-For entries are attacker-controlled; the proxy appends the real hop.
    assert client_ip_from_scope(scope([("x-forwarded-for", "1.2.3.4, 203.0.113.7")])) == "203.0.113.7"
    assert client_ip_from_scope(scope([("cf-connecting-ip", "198.51.100.2"), ("x-forwarded-for", "1.1.1.1")])) == "198.51.100.2"
    assert client_ip_from_scope(scope([])) == "10.0.0.9"


def test_pure_asgi_rate_limiter_returns_429_with_retry_after(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.app.middleware import SecurityHeadersMiddleware, SimpleRateLimitMiddleware

    app = FastAPI()

    @app.post("/api/auth/login")
    def login():
        return {"ok": True}

    app.add_middleware(SimpleRateLimitMiddleware, auth_per_min=2)
    app.add_middleware(SecurityHeadersMiddleware, hsts=True)
    client = TestClient(app)
    assert client.post("/api/auth/login").status_code == 200
    assert client.post("/api/auth/login").status_code == 200
    blocked = client.post("/api/auth/login")
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["error_code"] == "RATE_LIMIT_EXCEEDED"
    assert int(blocked.headers["retry-after"]) >= 1
    assert blocked.headers["x-frame-options"] == "DENY"
    assert "max-age" in blocked.headers["strict-transport-security"]
