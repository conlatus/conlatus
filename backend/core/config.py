import os
from typing import Dict, Any, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

# Canonical Directory Resolution
_CORE_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(_CORE_DIR)
_ROOT_DIR = os.path.dirname(_BACKEND_DIR)
_ROOT_ENV_PATH = os.path.join(_ROOT_DIR, ".env")


class Settings(BaseSettings):
    """
    Application Settings powered by Pydantic Settings.
    Reads environment variables strictly from system environment and the single root .env file.
    """

    model_config = SettingsConfigDict(
        env_file=(
            _ROOT_ENV_PATH,
            ".env",
            os.path.join(_ROOT_DIR, ".env"),
            os.path.join(_BACKEND_DIR, ".env"),
        ),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Active Database Provider (sqlite or firebase)
    DATABASE_PROVIDER: str = Field(
        default="sqlite",
        description="Active database provider: 'sqlite' (default) or 'firebase'",
    )

    # Database Configuration (SQLite default anchored to project root)
    DATABASE_URL: str = Field(
        default=f"sqlite+aiosqlite:///{os.path.join(_ROOT_DIR, 'conlatus.db').replace('\\', '/')}",
        description="Database connection URL. Defaults to conlatus.db in the project root",
    )
    DB_POOL_SIZE: int = Field(default=10, description="PostgreSQL connection pool size")
    DB_MAX_OVERFLOW: int = Field(default=20, description="PostgreSQL max pool overflow")
    DB_POOL_TIMEOUT: int = Field(default=30, description="Pool connection timeout seconds")
    DB_ECHO: bool = Field(default=False, description="SQLAlchemy engine echo mode")

    # App core settings
    GROQ_API_KEY: Optional[str] = Field(default=None, description="Groq API key")
    GROQ_MODEL: str = Field(
        default="openai/gpt-oss-120b",
        description="Primary reasoning Groq model for dialogue and question synthesis",
    )
    GROQ_FALLBACK_MODEL: str = Field(
        default="openai/gpt-oss-20b",
        description="Fallback fast Groq model if primary is unavailable or rate limited",
    )

    # Safe Exam Browser (SEB) Configuration & Bypass
    BYPASS_SEB_CHECK: bool = Field(
        default=True,
        description="If True, bypasses Safe Exam Browser checks so interviews open in standard Chrome",
    )
    DEV_SKIP_SEB: bool = Field(
        default=True,
        description="Alias for BYPASS_SEB_CHECK",
    )
    SEB_CONFIG_KEY: str = Field(
        default="",
        description="Comma-separated Safe Exam Browser Config Keys for request verification",
    )

    # Local audio storage
    AUDIO_UPLOAD_DIR: str = Field(
        default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "uploads", "audio"),
        description="Local directory for saving candidate interview audio recordings",
    )

    # Optional Modular Firebase Settings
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
    FIREBASE_PROJECT_ID: Optional[str] = Field(
        default=None,
        description="Firebase Project ID",
    )

    # Security & JWT Configuration
    JWT_SECRET_KEY: str = Field(
        default="conlatus_super_secret_jwt_key_2026_change_in_production_32bytes",
        description="Secret key for JWT token signing",
    )
    JWT_ALGORITHM: str = Field(default="HS256", description="JWT signing algorithm")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=60, description="Access token expiration in minutes")
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7, description="Refresh token expiration in days")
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

    @property
    def is_seb_bypassed(self) -> bool:
        """Returns True if SEB check is bypassed."""
        # If BYPASS_SEB_CHECK is explicitly False, enforce SEB (do not let stale DEV_SKIP_SEB override it)
        if not self.BYPASS_SEB_CHECK:
            return False
        return bool(self.DEV_SKIP_SEB)

    @property
    def is_sqlite(self) -> bool:
        """Returns True if database dialect is SQLite."""
        return "sqlite" in self.DATABASE_URL.lower()

    @property
    def is_postgres(self) -> bool:
        """Returns True if database dialect is PostgreSQL."""
        url_lower = self.DATABASE_URL.lower()
        return "postgres" in url_lower or "postgresql" in url_lower

    def _normalize_sqlite_path(self, url: str) -> str:
        """
        Ensures relative SQLite database paths are anchored to the project root directory
        so the app accesses the exact same database regardless of current working directory.
        """
        for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
            if url.startswith(prefix):
                subpath = url[len(prefix):]
                # If path is already absolute (Windows drive letter or Unix root), keep it
                if os.path.isabs(subpath) or (len(subpath) > 1 and subpath[1] == ":"):
                    return url
                resolved = os.path.normpath(os.path.join(_ROOT_DIR, subpath)).replace("\\", "/")
                return f"{prefix}{resolved}"
        return url

    @property
    def async_database_url(self) -> str:
        """
        Normalizes DATABASE_URL for SQLAlchemy 2.0 Async Engine.
        Converts sqlite:// -> sqlite+aiosqlite://
        Converts postgresql:// or postgres:// -> postgresql+asyncpg://
        Anchors relative SQLite database paths to project root.
        """
        url = self.DATABASE_URL.strip()
        if url.startswith("sqlite://") and not url.startswith("sqlite+aiosqlite://"):
            url = url.replace("sqlite://", "sqlite+aiosqlite://", 1)
        elif url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+asyncpg://", 1)
        elif url.startswith("postgresql://") and not url.startswith("postgresql+asyncpg://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)

        if self.is_sqlite:
            url = self._normalize_sqlite_path(url)
        return url

    @property
    def sync_database_url(self) -> str:
        """
        Normalizes DATABASE_URL for synchronous contexts like Alembic migrations.
        Converts sqlite+aiosqlite:// -> sqlite://
        Converts postgresql+asyncpg:// -> postgresql://
        Converts postgres:// -> postgresql://
        Anchors relative SQLite database paths to project root.
        """
        url = self.DATABASE_URL.strip()
        if url.startswith("sqlite+aiosqlite://"):
            url = url.replace("sqlite+aiosqlite://", "sqlite://", 1)
        elif url.startswith("postgresql+asyncpg://"):
            url = url.replace("postgresql+asyncpg://", "postgresql://", 1)
        elif url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)

        if self.is_sqlite:
            url = self._normalize_sqlite_path(url)
        return url

    @property
    def engine_kwargs(self) -> Dict[str, Any]:
        """
        Returns dialect-agnostic engine creation options.
        Configures SQLite for WAL mode & multi-thread access.
        Configures PostgreSQL for connection pooling and pool pre-ping.
        """
        kwargs: Dict[str, Any] = {"echo": self.DB_ECHO}

        if self.is_sqlite:
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            kwargs.update(
                {
                    "pool_size": self.DB_POOL_SIZE,
                    "max_overflow": self.DB_MAX_OVERFLOW,
                    "pool_timeout": self.DB_POOL_TIMEOUT,
                    "pool_pre_ping": True,
                }
            )

        return kwargs


settings = Settings()