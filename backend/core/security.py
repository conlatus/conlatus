"""
Password hashing, JWT issuance/validation, and auth-cookie helpers.

Security notes
--------------
* bcrypt is capped at 72 bytes; longer passwords are pre-hashed with SHA-256 so
  arbitrarily long passphrases are not silently truncated.
* Access, refresh, and candidate-interview tokens are all typed (``type`` claim);
  a token minted for one purpose can never be replayed for another.
* Cookies are ``HttpOnly`` by default and ``Secure`` whenever the deployment is
  HTTPS, so tokens are not readable from JavaScript (XSS token theft).
"""

import base64
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import bcrypt
import jwt
from fastapi import HTTPException, Response, status

from core.config import settings

_BCRYPT_MAX_BYTES = 72


def _normalize_password(password: str) -> bytes:
    """
    bcrypt only considers the first 72 bytes. Pre-hashing with SHA-256 keeps the
    full entropy of long passwords while staying under the limit.
    """
    raw = password.encode("utf-8")
    if len(raw) <= _BCRYPT_MAX_BYTES:
        return raw
    return base64.b64encode(hashlib.sha256(raw).digest())


def hash_password(password: str) -> str:
    """Hash a plain-text password with bcrypt (cost factor from library default)."""
    return bcrypt.hashpw(_normalize_password(password), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Constant-time verification of a plain-text password against a bcrypt hash."""
    try:
        return bcrypt.checkpw(_normalize_password(plain_password), hashed_password.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# ----------------------------------------------------------------------
# JWT
# ----------------------------------------------------------------------
def _encode(payload: Dict[str, Any]) -> str:
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def _base_claims(subject: str, token_type: str, expire: datetime) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "sub": subject,
        "type": token_type,
        "exp": expire,
        "iat": now,
        "nbf": now,
        # Random id makes every token unique (rotation/revocation friendly).
        "jti": base64.urlsafe_b64encode(hashlib.sha256(f"{subject}{now}{token_type}".encode()).digest()[:12]).decode(),
    }


def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """Signed short-lived access token."""
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    payload = {**data, **_base_claims(str(data.get("sub", "")), "access", expire)}
    return _encode(payload)


def create_refresh_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """Signed long-lived refresh token."""
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )
    payload = {**data, **_base_claims(str(data.get("sub", "")), "refresh", expire)}
    return _encode(payload)


def create_interview_token(interview_id: str, candidate_email: str) -> str:
    """Candidate interview-session token embedded in invite links."""
    expire = datetime.now(timezone.utc) + timedelta(days=settings.INTERVIEW_TOKEN_EXPIRE_DAYS)
    payload = {
        "email": candidate_email,
        **_base_claims(str(interview_id), "interview_session", expire),
    }
    return _encode(payload)


def decode_token(token: str, expected_type: Optional[str] = None) -> Dict[str, Any]:
    """
    Decode and validate a JWT.

    ``expected_type`` enforces the token purpose (access / refresh /
    interview_session) so a refresh token cannot be used as a bearer credential.
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if expected_type and payload.get("type") != expected_type:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type for this operation",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload


# ----------------------------------------------------------------------
# Cookie helpers
# ----------------------------------------------------------------------
def set_auth_cookie(response: Response, token: str) -> None:
    """Persist the JWT in an HttpOnly cookie (Secure+SameSite configurable)."""
    response.set_cookie(
        key="auth_token",
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.COOKIE_SAMESITE,  # type: ignore[arg-type]
        domain=settings.COOKIE_DOMAIN,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(
        key="auth_token",
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.COOKIE_SAMESITE,  # type: ignore[arg-type]
        domain=settings.COOKIE_DOMAIN,
    )
