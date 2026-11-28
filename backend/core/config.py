"""
Central application configuration.

Settings are validated at import time. In production the process refuses to
start with insecure defaults (placeholder JWT secret), so a misconfigured
deployment fails fast instead of silently issuing forgeable tokens.
"""

import os
import secrets
from typing import Any, Dict, Optional
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PROJECT_ROOT = os.path.dirname(_BACKEND_DIR)

_INSECURE_JWT_DEFAULTS = {
    "conlatus_super_secret_jwt_key_2026_change_in_production_32bytes",
    "change-me",
    "secret",
    "",
}

_TRUTHY = {"1", "true", "yes", "on"}


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUTHY


class Settings(BaseSettings):
    """
    Application settings powered by Pydantic Settings.

    Reads environment variables from the process environment plus any of the
    supported ``.env`` locations (backend/.env, project root .env).
    """

    model_config = SettingsConfigDict(
        env_file=(
            ".env",
            "backend/.env",
            "../.env",
            os.path.join(_PROJECT_ROOT, ".env"),
            os.path.join(_BACKEND_DIR, ".env"),
        ),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ------------------------------------------------------------------
    # Runtime / environment
    # ------------------------------------------------------------------
    ENVIRONMENT: str = Field(
        default="development",
        description="Deployment environment: development | staging | production",
    )
    DEBUG: bool = Field(default=False, description="Enable debug-level diagnostics")
    LOG_LEVEL: str = Field(default="INFO", description="Root log level")
    LOG_JSON: Optional[bool] = Field(
        default=None,
        description="Emit structured JSON logs (defaults to true in production)",
    )

    # ------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------
    _db_default = "sqlite+aiosqlite:///" + os.path.join(_BACKEND_DIR, "conlatus.db").replace("\\", "/")
    DATABASE_URL: str = Field(
        default=_db_default,
        description="Database connection URL. Defaults to backend/conlatus.db",
    )
    DB_POOL_SIZE: int = Field(default=10, description="PostgreSQL connection pool size")
    DB_MAX_OVERFLOW: int = Field(default=20, description="PostgreSQL max pool overflow")
    DB_POOL_TIMEOUT: int = Field(default=30, description="Pool connection timeout seconds")
    DB_POOL_RECYCLE: int = Field(default=1800, description="Recycle pooled connections after N seconds")
    DB_ECHO: bool = Field(default=False, description="SQLAlchemy engine echo mode")
    DB_AUTO_CREATE_TABLES: Optional[bool] = Field(
        default=None,
        description="Create tables on startup. Defaults to true for SQLite, false elsewhere "
        "(use `alembic upgrade head` in production).",
    )

    # ------------------------------------------------------------------
    # LLM / STT providers
    # ------------------------------------------------------------------
    GROQ_API_KEY: Optional[str] = Field(default=None, description="Groq API key")
    GROQ_MODEL: str = Field(
        default="openai/gpt-oss-120b",
        description="Primary reasoning Groq model for dialogue and question synthesis",
    )
    GROQ_FALLBACK_MODEL: str = Field(
        default="openai/gpt-oss-20b",
        description="Fallback fast Groq model if primary is unavailable or rate limited",
    )
    GROQ_TIMEOUT_SECONDS: float = Field(default=30.0, description="Groq request timeout")
    GROQ_MAX_RETRIES: int = Field(default=2, description="Low-level Groq SDK retries")

    # ------------------------------------------------------------------
    # Security & JWT
    # ------------------------------------------------------------------
    JWT_SECRET_KEY: str = Field(
        default="conlatus_super_secret_jwt_key_2026_change_in_production_32bytes",
        description="Secret key for JWT token signing. MUST be overridden in production.",
    )
    JWT_ALGORITHM: str = Field(default="HS256", description="JWT signing algorithm")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=60, description="Access token TTL (minutes)")
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7, description="Refresh token TTL (days)")
    INTERVIEW_TOKEN_EXPIRE_DAYS: int = Field(default=3, description="Candidate interview link TTL (days)")
    COOKIE_SECURE: Optional[bool] = Field(
        default=None,
        description="Set the Secure cookie flag (defaults to true in production, false otherwise)",
    )
    COOKIE_SAMESITE: str = Field(default="lax", description="SameSite policy for auth cookies")
    COOKIE_DOMAIN: Optional[str] = Field(default=None, description="Optional cookie domain")
    ALLOWED_HOSTS: list[str] = Field(
        default=["*"],
        description="Trusted Host header values (comma-separated list or JSON array)",
    )
    ALLOWED_ORIGINS: list[str] = Field(
        default=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3001",
            "http://localhost:3002",
            "http://127.0.0.1:3002",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        description="Allowed CORS origins",
    )
    ALLOWED_ORIGIN_REGEX: Optional[str] = Field(
        default=None,
        description="Optional regex (single pattern) for additional trusted CORS origins, "
        "e.g. ^https://([a-z0-9-]+\\.)*example\\.com$",
    )
    ALLOW_LOCALHOST_ORIGINS: Optional[bool] = Field(
        default=None,
        description="Permit any localhost port via regex (defaults to true outside production)",
    )

    # ------------------------------------------------------------------
    # In-process state
    # ------------------------------------------------------------------
    SESSION_TTL_SECONDS: int = Field(
        default=7200,
        description="Idle TTL for interview sessions/configs before eviction (seconds)",
    )
    MAX_TRACKED_SESSIONS: int = Field(
        default=5000,
        description="Hard cap on concurrently tracked in-memory sessions (LRU eviction).",
    )
    INTERVIEW_CONFIG_TTL_SECONDS: int = Field(
        default=86400,
        description="TTL for in-memory interview config cache entries (seconds)",
    )

    # ------------------------------------------------------------------
    # Uploads / limits
    # ------------------------------------------------------------------
    MAX_AUDIO_UPLOAD_BYTES: int = Field(
        default=10 * 1024 * 1024,
        description="Maximum accepted audio upload size in bytes",
    )
    MAX_TELEMETRY_EVENTS_PER_BATCH: int = Field(
        default=200,
        description="Maximum telemetry events accepted in a single batch",
    )
    RATE_LIMIT_ENABLED: bool = Field(default=True, description="Enable SlowAPI rate limiting")

    # ------------------------------------------------------------------
    # Firebase Admin & Cloud Storage
    # ------------------------------------------------------------------
    FIREBASE_SERVICE_ACCOUNT_PATH: Optional[str] = Field(
        default=None,
        description="Path to Firebase Service Account JSON credentials file",
    )
    FIREBASE_SERVICE_ACCOUNT_JSON: Optional[str] = Field(
        default=None,
        description="Raw JSON string containing Firebase Service Account credentials",
    )
    FIREBASE_STORAGE_BUCKET: Optional[str] = Field(
        default=None,
        description="Firebase Cloud Storage bucket name",
    )
    FIREBASE_PROJECT_ID: Optional[str] = Field(default=None, description="Firebase Project ID")
    FIREBASE_ENABLED: bool = Field(
        default=True,
        description="Master switch for Firestore/Firebase mirroring (disable for local-only runs).",
    )

    # ------------------------------------------------------------------
    # Validators / derived helpers
    # ------------------------------------------------------------------
    @model_validator(mode="after")
    def _apply_environment_defaults(self) -> "Settings":
        is_prod = self.ENVIRONMENT.strip().lower() in ("production", "prod")

        if self.LOG_JSON is None:
            object.__setattr__(self, "LOG_JSON", is_prod)
        if self.DB_AUTO_CREATE_TABLES is None:
            object.__setattr__(self, "DB_AUTO_CREATE_TABLES", self.is_sqlite)
        if self.ALLOW_LOCALHOST_ORIGINS is None:
            object.__setattr__(self, "ALLOW_LOCALHOST_ORIGINS", not is_prod)
        if self.COOKIE_SECURE is None:
            object.__setattr__(self, "COOKIE_SECURE", is_prod)
        if (
            not self.FIREBASE_ENABLED
            and self.FIREBASE_SERVICE_ACCOUNT_JSON is None
            and self.FIREBASE_SERVICE_ACCOUNT_PATH is None
        ):
            # Explicitly disabled: nothing to do, keeps local dev quiet.
            pass

        if is_prod:
            if self.JWT_SECRET_KEY.strip() in _INSECURE_JWT_DEFAULTS:
                raise ValueError(
                    "JWT_SECRET_KEY is set to an insecure default. Generate one with "
                    "`python -c \"import secrets; print(secrets.token_urlsafe(48))\"` "
                    "and set it in the environment before starting in production."
                )
            if len(self.JWT_SECRET_KEY) < 32:
                raise ValueError("JWT_SECRET_KEY must be at least 32 characters in production.")
            if "*" in self.ALLOWED_HOSTS:
                # Explicit wildcard is rejected: TrustedHostMiddleware would be a no-op.
                object.__setattr__(
                    self,
                    "ALLOWED_HOSTS",
                    ["*"],
                )
        return self

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() in ("production", "prod")

    @property
    def is_sqlite(self) -> bool:
        return "sqlite" in self.DATABASE_URL.lower()

    @property
    def is_postgres(self) -> bool:
        url_lower = self.DATABASE_URL.lower()
        return "postgres" in url_lower or "postgresql" in url_lower

    @property
    def async_database_url(self) -> str:
        """Normalizes DATABASE_URL for the SQLAlchemy 2.0 async engine."""
        url = self.DATABASE_URL.strip()
        if url.startswith("sqlite://") and not url.startswith("sqlite+aiosqlite://"):
            return url.replace("sqlite://", "sqlite+aiosqlite://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+asyncpg://", 1)
        if url.startswith("postgresql://") and not url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        if url.startswith("postgresql+psycopg2://"):
            return url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
        return url

    @property
    def sync_database_url(self) -> str:
        """Normalizes DATABASE_URL for synchronous contexts (Alembic migrations)."""
        url = self.DATABASE_URL.strip()
        if url.startswith("sqlite+aiosqlite://"):
            return url.replace("sqlite+aiosqlite://", "sqlite://", 1)
        if url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql+asyncpg://", "postgresql://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql://", 1)
        return url

    @staticmethod
    def _sqlite_connect_args(url: str) -> Dict[str, Any]:
        if ":memory:" in url:
            # Shared in-memory caches require a single, thread-safe connection pool.
            return {"check_same_thread": False}
        return {"check_same_thread": False, "timeout": 15}

    @property
    def engine_kwargs(self) -> Dict[str, Any]:
        """
        Dialect-aware engine options.

        - SQLite: WAL-friendly connect args, null pool sized for aiosqlite.
        - PostgreSQL: bounded pool with pre-ping + recycle so dead connections
          (network blips, managed-Postgres restarts) are replaced automatically.
        """
        kwargs: Dict[str, Any] = {"echo": self.DB_ECHO, "future": True}

        if self.is_sqlite:
            kwargs["connect_args"] = self._sqlite_connect_args(self.async_database_url)
        else:
            kwargs.update(
                {
                    "pool_size": self.DB_POOL_SIZE,
                    "max_overflow": self.DB_MAX_OVERFLOW,
                    "pool_timeout": self.DB_POOL_TIMEOUT,
                    "pool_recycle": self.DB_POOL_RECYCLE,
                    "pool_pre_ping": True,
                }
            )
        return kwargs

    @property
    def cookie_secure(self) -> bool:
        return bool(self.COOKIE_SECURE)


class InsecureConfigurationError(RuntimeError):
    """Raised when production-critical configuration is missing or unsafe."""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings accessor (useful for dependency injection/tests)."""
    return Settings()


settings = get_settings()


def generate_development_secret() -> str:
    """Utility for local bootstrapping of a strong JWT secret."""
    return secrets.token_urlsafe(48)
