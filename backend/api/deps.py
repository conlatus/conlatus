"""
Shared FastAPI dependencies: authentication, RBAC, and session ownership.

Token *purpose* is enforced at decode time (access vs refresh vs interview), and
candidate sessions are bound to the interview that issued the token so a valid
link for one interview cannot be used to read or drive another.
"""

import uuid
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.security import decode_token
from core.session import session_store
from models.user import User

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/login",
    auto_error=False,
)

_STAFF_ROLES = ("admin", "recruiter")


async def get_token_from_header_or_cookie(
    request: Request,
    header_token: Optional[str] = Depends(oauth2_scheme),
) -> str:
    """Extract the JWT from the Authorization header or the ``auth_token`` cookie."""
    if header_token:
        return header_token

    cookie_token = request.cookies.get("auth_token")
    if cookie_token:
        return cookie_token

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated. Missing Authorization header or auth_token cookie.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    token: str = Depends(get_token_from_header_or_cookie),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Resolve the authenticated staff user (access tokens only)."""
    payload = decode_token(token, expected_type="access")

    subject = payload.get("sub")
    try:
        user_id = uuid.UUID(str(subject))
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed token payload: missing or invalid subject",
            headers={"WWW-Authenticate": "Bearer"},
        )

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User associated with token no longer exists",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account has been deactivated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


async def get_current_admin(current_user: User = Depends(get_current_user)) -> User:
    """RBAC guard for recruiter/admin endpoints."""
    if (current_user.role or "").lower() not in _STAFF_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Recruiter or Administrator privileges required.",
        )
    return current_user


async def get_candidate_token(
    request: Request,
    header_token: Optional[str] = Depends(oauth2_scheme),
) -> str:
    """Extract a candidate token from the header or candidate/auth cookie."""
    if header_token:
        return header_token

    cookie_token = request.cookies.get("candidate_token") or request.cookies.get("auth_token")
    if cookie_token:
        return cookie_token

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated. Missing Authorization header or candidate token cookie.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def verify_interview_token(token: str = Depends(get_candidate_token)) -> dict:
    """Validate a candidate interview-session token (purpose-checked)."""
    return decode_token(token, expected_type="interview_session")


async def require_session_owner(
    session_id: str,
    token_payload: dict = Depends(verify_interview_token),
) -> dict:
    """
    Authorize a turn against a specific in-memory session.

    The session records the interview id it was started for; a token issued for a
    different interview cannot drive this one. Sessions created before the binding
    was introduced (``interview_id is None``) remain accessible for compatibility.
    """
    session = session_store.get_session(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interview session '{session_id}' not found or expired.",
        )

    bound_interview = getattr(session, "interview_id", None)
    token_interview = token_payload.get("sub")
    if bound_interview and token_interview and str(bound_interview) != str(token_interview):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This session does not belong to the presented interview token.",
        )
    return token_payload
