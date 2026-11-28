"""
Conlatus API entrypoint.

Middleware order matters (outermost first):
  RequestContext  -> correlation id, security headers, access log, latency
  GZip            -> compress JSON/large responses
  CORS            -> browser access from the Next.js app
  TrustedHost     -> reject unexpected Host headers (host-header attacks)

Liveness/readiness are separate endpoints so orchestrators (Kubernetes, Fly,
Render) can distinguish "process up" from "dependencies reachable".
"""

import asyncio
import os
import sys
import time
from contextlib import asynccontextmanager

from dotenv import load_dotenv

# Ensure the backend package root is importable when launched as `main:app`.
_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if _CURRENT_DIR not in sys.path:
    sys.path.insert(0, _CURRENT_DIR)

_ROOT_DIR = os.path.dirname(_CURRENT_DIR)
load_dotenv(os.path.join(_ROOT_DIR, ".env"))
load_dotenv(os.path.join(_CURRENT_DIR, ".env"), override=True)

from fastapi import APIRouter, FastAPI, Request, status  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from slowapi import _rate_limit_exceeded_handler  # noqa: E402
from slowapi.errors import RateLimitExceeded  # noqa: E402
from starlette.middleware.trustedhost import TrustedHostMiddleware  # noqa: E402

import rubric_config  # noqa: E402
from core.config import settings  # noqa: E402
from core.database import check_database, dispose_engine, init_db  # noqa: E402
from core.llm import (  # noqa: E402
    LLMAPIError,
    LLMAuthenticationError,
    LLMMissingApiKeyError,
    LLMRateLimitError,
)
from core.logging_config import configure_logging, get_request_id  # noqa: E402
from core.middleware import RequestContextMiddleware  # noqa: E402
from core.ratelimit import limiter  # noqa: E402
from core.session import session_store  # noqa: E402

STARTED_AT = time.time()

configure_logging(level=settings.LOG_LEVEL, json_logs=bool(settings.LOG_JSON))


async def _session_janitor(interval_seconds: int = 300) -> None:
    """Periodically evict expired in-memory sessions/configs."""
    from core.interview_store import interview_store

    while True:
        try:
            await asyncio.sleep(interval_seconds)
            removed_sessions = session_store.purge_expired()
            removed_configs = interview_store._cache.purge_expired()
            if removed_sessions or removed_configs:
                import logging

                logging.getLogger(__name__).info(
                    "Evicted %s expired sessions and %s expired interview configs",
                    removed_sessions,
                    removed_configs,
                )
        except asyncio.CancelledError:  # pragma: no cover - shutdown path
            raise
        except Exception:  # pragma: no cover - janitor must never crash the app
            import logging

            logging.getLogger(__name__).exception("Session janitor iteration failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    import logging

    logger = logging.getLogger("conlatus.startup")

    # 0. Schema bootstrap (SQLite dev convenience; production uses Alembic)
    await init_db()

    # 1. Rubric config validation (fails fast on invalid weights/question counts)
    rubric_config.validate_rubric_config()

    # 2. Optional Firestore connectivity probe
    if settings.FIREBASE_ENABLED:
        try:
            from core.firebase import get_firestore_client

            db_client = get_firestore_client()
            if db_client:
                logger.info("Cloud Firestore mirror active for project: %s", db_client.project)
        except Exception as fs_init_err:  # pragma: no cover - optional dependency
            logger.info("Firestore startup note: %s", fs_init_err)
    else:
        logger.info("Firestore mirroring disabled (FIREBASE_ENABLED=false)")

    # 3. Loud validation of the LLM key (skipped in tests)
    is_testing = os.environ.get("TESTING", "").lower() == "true"
    if not is_testing and not settings.GROQ_API_KEY:
        raise RuntimeError(
            "GROQ_API_KEY environment variable is missing or empty. "
            "Please create a .env file at the project root containing "
            "GROQ_API_KEY=<your_groq_api_key> before starting the Conlatus backend."
        )

    if settings.is_production and settings.is_sqlite:
        logger.warning(
            "Production is running on SQLite. Use PostgreSQL (DATABASE_URL=postgresql+asyncpg://...) "
            "for concurrent multi-instance deployments."
        )

    janitor = asyncio.create_task(_session_janitor(), name="session-janitor")
    logger.info(
        "Conlatus API ready (env=%s, model=%s, sqlite=%s)",
        settings.ENVIRONMENT,
        settings.GROQ_MODEL,
        settings.is_sqlite,
    )

    try:
        yield
    finally:
        janitor.cancel()
        try:
            await janitor
        except (asyncio.CancelledError, Exception):
            pass
        await dispose_engine()
        logger.info("Conlatus API shutdown complete")


app = FastAPI(
    title="Conlatus AI Interview Platform — API",
    description="FastAPI stateless JWT authentication, audio interview loops, and admin suite",
    version="0.3.0",
    lifespan=lifespan,
    # Hide interactive docs in production unless explicitly enabled.
    docs_url="/docs" if not settings.is_production else None,
    redoc_url="/redoc" if not settings.is_production else None,
    openapi_url="/openapi.json" if not settings.is_production else None,
    # Framework-level request body cap (multi-GB uploads are rejected while
    # streaming, before they are buffered). Per-route callbacks raise 413 with
    # the configured byte budget in ``MAX_AUDIO_UPLOAD_BYTES``.
    max_body_size=settings.MAX_AUDIO_UPLOAD_BYTES + 1024,
)

# ----------------------------------------------------------------------
# Middleware
# ----------------------------------------------------------------------
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=settings.ALLOWED_HOSTS,
)

# Combine the optional configured pattern with the localhost pattern (dev only)
# so hosted previews / multi-domain deployments can be allowed via env alone.
_origin_patterns = [
    p
    for p in (
        settings.ALLOWED_ORIGIN_REGEX,
        r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$"
        if settings.ALLOW_LOCALHOST_ORIGINS
        else None,
    )
    if p
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_origin_regex="|".join(f"(?:{p})" for p in _origin_patterns) if _origin_patterns else None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    expose_headers=["X-Request-ID"],
    max_age=600,
)

app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(RequestContextMiddleware)

# ----------------------------------------------------------------------
# Exception handlers
# ----------------------------------------------------------------------
@app.exception_handler(LLMAuthenticationError)
async def auth_error_handler(request: Request, exc: LLMAuthenticationError):
    return JSONResponse(status_code=status.HTTP_401_UNAUTHORIZED, content={"detail": str(exc)})


@app.exception_handler(LLMRateLimitError)
async def rate_limit_error_handler(request: Request, exc: LLMRateLimitError):
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={"detail": str(exc)},
        headers={"Retry-After": "5"},
    )


@app.exception_handler(LLMMissingApiKeyError)
async def missing_key_error_handler(request: Request, exc: LLMMissingApiKeyError):
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "LLM provider is not configured."},
    )


@app.exception_handler(LLMAPIError)
async def api_error_handler(request: Request, exc: LLMAPIError):
    return JSONResponse(status_code=status.HTTP_502_BAD_GATEWAY, content={"detail": str(exc)})


# ----------------------------------------------------------------------
# Routers
# ----------------------------------------------------------------------
from routers.admin import router as admin_router  # noqa: E402
from routers.admin_questions import router as admin_questions_router  # noqa: E402
from routers.auth import router as auth_router  # noqa: E402
from routers.interview import router as interview_router  # noqa: E402
from routers.reports import router as reports_router  # noqa: E402

app.include_router(auth_router)
app.include_router(interview_router)
app.include_router(admin_router)
app.include_router(admin_questions_router)
app.include_router(reports_router)

# ----------------------------------------------------------------------
# Operational endpoints
# ----------------------------------------------------------------------
ops_router = APIRouter(tags=["ops"])


@ops_router.get("/")
def root():
    return {"status": "ok", "app": "Conlatus API", "role": rubric_config.ROLE_TITLE}


@ops_router.get("/health")
async def health():
    """Liveness + dependency readiness probe."""
    db_ok = await check_database()
    healthy = db_ok
    return JSONResponse(
        status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "status": "ok" if healthy else "degraded",
            "app": "Conlatus API",
            "version": app.version,
            "environment": settings.ENVIRONMENT,
            "uptime_seconds": round(time.time() - STARTED_AT, 1),
            "request_id": get_request_id(),
            "checks": {
                "database": "ok" if db_ok else "unavailable",
                "llm_configured": bool(settings.GROQ_API_KEY),
                "firestore_enabled": settings.FIREBASE_ENABLED,
            },
            "sessions": session_store.stats(),
        },
    )


@ops_router.get("/livez", include_in_schema=False)
async def livez():
    """Pure liveness: the process can serve traffic (no dependency checks)."""
    return {"status": "alive"}


@ops_router.get("/readyz", include_in_schema=False)
async def readyz():
    """Readiness: dependencies required to serve traffic are reachable."""
    db_ok = await check_database()
    return JSONResponse(
        status_code=status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "ready" if db_ok else "not_ready", "database": db_ok},
    )


app.include_router(ops_router)


if not settings.is_production:

    @app.get("/dev/dashboard", include_in_schema=False)
    def dev_dashboard():
        from fastapi.responses import HTMLResponse

        dashboard_path = os.path.join(os.path.dirname(__file__), "static", "dashboard.html")
        with open(dashboard_path, "r", encoding="utf-8") as f:
            return HTMLResponse(f.read())


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
        reload=not settings.is_production,
        workers=1 if settings.is_production is False else int(os.environ.get("WEB_CONCURRENCY", "1")),
        proxy_headers=os.environ.get("TRUST_PROXY_HEADERS", "").lower() in ("1", "true", "yes"),
    )
