"""Central application configuration loaded safely from environment variables.

Uses ``pydantic-settings`` so values come from process environment variables
or a local ``.env`` file without hardcoding secrets or API keys.
"""

from __future__ import annotations

from functools import lru_cache
import os
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings shared across backend, MCP server, and agent."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Application & Environment ---
    app_env: Literal["development", "test", "production"] = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # --- Database (SQLite locally; PostgreSQL in production) ---
    database_url: str = "sqlite:///./twiggy.db"
    allow_sqlite_in_production: bool = False
    sql_echo: bool = False

    # --- Service URLs (single Render service hosts API + /mcp) ---
    backend_base_url: str = "http://127.0.0.1:8000"
    mcp_endpoint_url: str = "http://127.0.0.1:8000/mcp"
    mcp_backend_timeout_seconds: float = 15.0
    mcp_allowed_hosts: str = ""
    render_external_hostname: str | None = None

    # --- Dataset Source (read-only) ---
    dataset_dir: str = "twiggy_genie_v1"

    # --- LLM Provider (optional; no API key required during scaffolding) ---
    llm_provider: Literal["none", "gemini", "groq"] = "none"
    llm_model: str = ""
    llm_timeout_seconds: float = 30.0
    agent_max_steps: int = 8
    agent_max_history_messages: int = 20
    # Per-turn grounding context (live cart, recently shown dishes, past-order
    # preferences, local meal period). Weather uses Open-Meteo (no key) and is
    # opt-in because it makes an outbound request.
    agent_context_enabled: bool = True
    weather_enabled: bool = False
    gemini_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None

    # --- Security, Guardrails & Order Policy ---
    auth_token_ttl_seconds: int = 604800  # 7 days
    eval_token_ttl_seconds: int = 3600  # 1 hour
    confirmation_ttl_seconds: int = 300
    # Single-use token proving the user explicitly agreed to cancel one specific order.
    cancellation_consent_ttl_seconds: int = 120
    high_value_threshold_inr: int = 2000
    enforce_open_hours: bool = False
    strict_budget_enforcement: bool = False
    clock_tz: str = "Asia/Kolkata"

    # --- Lightweight Per-IP Rate Limiting (generous defaults avoid evaluator 429s) ---
    rate_limit_enabled: bool = True
    eval_token_rate_limit_per_min: int = 120
    auth_rate_limit_per_min: int = 60
    chat_rate_limit_per_min: int = 120
    # /mcp also carries the agent's own tool traffic, so keep this generous.
    mcp_rate_limit_per_min: int = 1200

    # --- Delivery ETA Assumptions (configurable) ---
    avg_speed_kmh: float = 25.0
    handoff_buffer_minutes: int = 5
    prep_aggregation: Literal["max", "sum"] = "max"

    # --- Pricing Defaults (start at zero; configurable) ---
    flat_delivery_fee_inr: int = 0
    free_delivery_threshold_inr: int = 0
    tax_rate: float = 0.0

    # --- Order Lifecycle Simulation Delays (seconds) ---
    accept_delay_sec: int = 20
    prep_start_sec: int = 45
    dispatch_sec: int = 180
    deliver_sec: int = 360

    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Normalize legacy ``postgres://`` / ``postgresql://`` URLs for psycopg 3."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("DATABASE_URL must not be empty.")
        if cleaned.startswith("postgres://"):
            return "postgresql+psycopg://" + cleaned[len("postgres://") :]
        if cleaned.startswith("postgresql://"):
            return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
        return cleaned

    @field_validator("clock_tz")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Ensure configured timezone is a valid IANA timezone name."""
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid CLOCK_TZ timezone: {value!r}") from exc
        return value

    @field_validator(
        "auth_token_ttl_seconds",
        "eval_token_ttl_seconds",
        "confirmation_ttl_seconds",
        "cancellation_consent_ttl_seconds",
        "high_value_threshold_inr",
        "agent_max_steps",
        "agent_max_history_messages",
    )
    @classmethod
    def validate_positive_ints(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("Value must be strictly positive.")
        return value

    @field_validator("avg_speed_kmh", "mcp_backend_timeout_seconds", "llm_timeout_seconds")
    @classmethod
    def validate_speed(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("Value must be greater than zero.")
        return value

    @field_validator(
        "handoff_buffer_minutes",
        "flat_delivery_fee_inr",
        "free_delivery_threshold_inr",
        "accept_delay_sec",
        "prep_start_sec",
        "dispatch_sec",
        "deliver_sec",
        "eval_token_rate_limit_per_min",
        "auth_rate_limit_per_min",
        "chat_rate_limit_per_min",
        "mcp_rate_limit_per_min",
    )
    @classmethod
    def validate_non_negative_ints(cls, value: int) -> int:
        if value < 0:
            raise ValueError("Value must be zero or greater.")
        return value

    @field_validator("tax_rate")
    @classmethod
    def validate_tax_rate(cls, value: float) -> float:
        if not (0.0 <= value <= 1.0):
            raise ValueError("TAX_RATE must be between 0.0 and 1.0.")
        return value

    @model_validator(mode="after")
    def validate_production_database(self) -> "Settings":
        """Prevent accidental ephemeral SQLite deployments in production."""
        if (
            self.app_env == "production"
            and self.is_sqlite
            and not self.allow_sqlite_in_production
        ):
            raise ValueError(
                "APP_ENV=production requires PostgreSQL (DATABASE_URL). "
                "Set ALLOW_SQLITE_IN_PRODUCTION=true only for intentional ephemeral demos."
            )
        return self

    @model_validator(mode="after")
    def resolve_production_loopback_urls(self) -> "Settings":
        """Keep internal MCP/API loopback aligned with Render's runtime ``PORT``."""
        if self.app_env == "production":
            raw_port = os.environ.get("PORT", "").strip()
            if raw_port.isdigit() and int(raw_port) > 0:
                if "backend_base_url" not in self.model_fields_set:
                    self.backend_base_url = f"http://127.0.0.1:{int(raw_port)}"
                if "mcp_endpoint_url" not in self.model_fields_set:
                    self.mcp_endpoint_url = f"{self.backend_base_url.rstrip('/')}/mcp"
        return self

    @model_validator(mode="after")
    def validate_lifecycle_order(self) -> "Settings":
        """Ensure simulated order status thresholds are monotonically non-decreasing."""
        if not (
            self.accept_delay_sec
            <= self.prep_start_sec
            <= self.dispatch_sec
            <= self.deliver_sec
        ):
            raise ValueError(
                "Order lifecycle delays must satisfy "
                "accept_delay_sec <= prep_start_sec <= dispatch_sec <= deliver_sec."
            )
        return self

    @property
    def is_sqlite(self) -> bool:
        """Return True when the configured database uses SQLite."""
        return self.database_url.startswith("sqlite")

    @property
    def timezone(self) -> ZoneInfo:
        """Return the configured IANA ZoneInfo instance."""
        return ZoneInfo(self.clock_tz)

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins (stripping trailing slashes)."""
        return [
            origin.strip().rstrip("/")
            for origin in self.cors_origins.split(",")
            if origin.strip().rstrip("/")
        ]

    @property
    def mcp_allowed_hosts_list(self) -> list[str]:
        """Return Host header allowlist for MCP Streamable HTTP transport security."""
        hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", "testserver"]
        if self.mcp_allowed_hosts:
            for item in self.mcp_allowed_hosts.split(","):
                cleaned = item.strip()
                if cleaned and cleaned not in hosts:
                    hosts.append(cleaned)
        if self.render_external_hostname:
            host = self.render_external_hostname.strip()
            if host and host not in hosts:
                hosts.append(host)
            if host and f"{host}:*" not in hosts:
                hosts.append(f"{host}:*")
        return hosts


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings singleton loaded from env / ``.env``."""
    return Settings()
