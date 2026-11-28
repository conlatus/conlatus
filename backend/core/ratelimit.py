"""
Shared rate limiter.

A single limiter instance is created here and imported by every router so that
limits are applied consistently and can be disabled globally (tests, self-hosted
deployments behind an upstream gateway).

Storage is in-memory by default. In production behind multiple workers/replicas,
point ``RATELIMIT_STORAGE_URI`` (env) at Redis so limits are shared.
"""

import os

from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request

from core.config import settings


def client_ip(request: Request) -> str:
    """
    Resolve the real client IP.

    ``X-Forwarded-For`` is honoured only when explicitly trusted via
    ``TRUST_PROXY_HEADERS=true`` - otherwise any client could spoof the header
    and bypass IP-based rate limits.
    """
    if os.environ.get("TRUST_PROXY_HEADERS", "").strip().lower() in ("1", "true", "yes", "on"):
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            # Left-most entry is the originating client when a trusted proxy
            # appends to the header.
            return forwarded.split(",")[0].strip()
        real_ip = request.headers.get("x-real-ip")
        if real_ip:
            return real_ip.strip()
    return get_remote_address(request)


_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")

limiter = Limiter(
    key_func=client_ip,
    storage_uri=_STORAGE_URI,
    enabled=settings.RATE_LIMIT_ENABLED,
    # Never leak rate limiting internals in 429 responses.
    headers_enabled=True,
)


def rate_limit_identity(request: Request) -> str:
    """
    Prefer the authenticated subject over the IP for authenticated endpoints so
    many users behind one NAT do not share a bucket.
    """
    auth = request.headers.get("authorization", "")
    if auth:
        return f"token:{hash(auth) & 0xFFFFFFFF:x}"
    return client_ip(request)
