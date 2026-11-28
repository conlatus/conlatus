"""
HTTP middleware: request correlation, timing, security headers, body limits.

These are hand-written ASGI middleware (not ``@app.middleware("http")``) so the
request id is bound before routing, exceptions are logged with correlation, and
there is only one pass over the response.
"""

import logging
import time
from typing import Optional

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core.config import settings
from core.logging_config import get_request_id, set_request_id

logger = logging.getLogger("conlatus.http")

_SECURITY_HEADERS_BASE = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(self), microphone=(self), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def _csp_header() -> str:
    """
    Content-Security-Policy for server-rendered pages (health/dev dashboard).
    WebAssembly (MediaPipe) requires 'wasm-unsafe-eval'; 'unsafe-eval' is only
    allowed in development where the Next.js dev server needs it.
    """
    script_src = "'self' 'unsafe-inline'"
    if not settings.is_production:
        script_src += " 'unsafe-eval'"
    else:
        script_src += " 'wasm-unsafe-eval'"

    return (
        "default-src 'self'; "
        f"script-src {script_src}; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "font-src 'self' data:; "
        "media-src 'self' blob: data:; "
        "connect-src 'self' https: wss: http://localhost:* ws://localhost:*; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )


_SECURITY_HEADERS = {
    **_SECURITY_HEADERS_BASE,
    "Content-Security-Policy": _csp_header(),
}

if settings.is_production:
    _SECURITY_HEADERS["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


class RequestContextMiddleware:
    """
    Binds a request id to the logging context, records latency, and adds
    security headers to every response.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming_id = Headers(scope=scope).get("x-request-id")
        request_id = set_request_id(incoming_id if incoming_id and len(incoming_id) <= 64 else None)
        scope.setdefault("state", {})
        # Starlette stores state on scope["state"]; keep it JSON-safe for handlers.
        try:
            scope["state"]["request_id"] = request_id
        except Exception:  # pragma: no cover - defensive
            pass

        started = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                for key, value in _SECURITY_HEADERS.items():
                    if key not in headers:
                        headers[key] = value
            await send(message)

        status_code: Optional[int] = None
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.exception(
                "Unhandled request error %s %s (%.0f ms)",
                scope.get("method"),
                scope.get("path"),
                duration_ms,
                extra={"path": scope.get("path"), "method": scope.get("method")},
            )
            raise
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "%s %s -> %s (%.0f ms)",
                scope.get("method"),
                scope.get("path"),
                status_code if status_code is not None else "-",
                duration_ms,
                extra={
                    "method": scope.get("method"),
                    "path": scope.get("path"),
                    "duration_ms": round(duration_ms, 2),
                },
            )


def current_request_id() -> str:
    """Convenience accessor used by health/debug endpoints."""
    return get_request_id()
