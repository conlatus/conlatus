import os
from typing import Dict, Any, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    """
    Application Settings powered by Pydantic Settings.
    Reads environment variables from system environment and backend/.env.
    """

    model_config = SettingsConfigDict(
        env_file=(
            ".env",
            "backend/.env",
            "../.env",
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"),
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", ".env"),
        ),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database Configuration
    _db_default = "sqlite+aiosqlite:///" + os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'conlatus.db').replace('\\', '/')
    DATABASE_URL: str = Field(
        default=_db_default,
        description="Database connection URL. Defaults to backend/conlatus.db",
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

    # Firebase Admin & Cloud Storage Configuration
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
        description="Firebase Cloud Storage bucket name (e.g., your-project-id.appspot.com or your-project-id.firebasestorage.app)",
    )
    FIREBASE_PROJECT_ID: Optional[str] = Field(
        default=None,
        description="Firebase Project ID",
    )


    @property
    def is_sqlite(self) -> bool:
        """Returns True if database dialect is SQLite."""
        return "sqlite" in self.DATABASE_URL.lower()

    @property
    def is_postgres(self) -> bool:
        """Returns True if database dialect is PostgreSQL."""
        url_lower = self.DATABASE_URL.lower()
        return "postgres" in url_lower or "postgresql" in url_lower

    @property
    def async_database_url(self) -> str:
        """
        Normalizes DATABASE_URL for SQLAlchemy 2.0 Async Engine.
        Converts sqlite:// -> sqlite+aiosqlite://
        Converts postgresql:// or postgres:// -> postgresql+asyncpg://
        """
        url = self.DATABASE_URL.strip()
        if url.startswith("sqlite://") and not url.startswith("sqlite+aiosqlite://"):
            return url.replace("sqlite://", "sqlite+aiosqlite://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+asyncpg://", 1)
        if url.startswith("postgresql://") and not url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url

    @property
    def sync_database_url(self) -> str:
        """
        Normalizes DATABASE_URL for synchronous contexts like Alembic migrations.
        Converts sqlite+aiosqlite:// -> sqlite://
        Converts postgresql+asyncpg:// -> postgresql://
        """
        url = self.DATABASE_URL.strip()
        if url.startswith("sqlite+aiosqlite://"):
            return url.replace("sqlite+aiosqlite://", "sqlite://", 1)
        if url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql+asyncpg://", "postgresql://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql://", 1)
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
