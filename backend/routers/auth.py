"""Recruiter/admin authentication: registration, login, Firebase SSO, refresh."""

import logging
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.deps import get_current_user
from core.database import get_db
from core.firebase import verify_firebase_token
from core.ratelimit import limiter
from core.security import (
    clear_auth_cookie,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    set_auth_cookie,
    verify_password,
)
from models.company import Company
from models.user import User
from schemas.auth import (
    FirebaseAuthRequest,
    LoginRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication & Authorization"])


async def _find_or_create_company(db: AsyncSession, name: str) -> Company:
    stmt = select(Company).where(Company.name == name)
    company = (await db.execute(stmt)).scalar_one_or_none()
    if company is None:
        company = Company(name=name)
        db.add(company)
        await db.flush()
    return company


def _issue_tokens(user: User, response: Response) -> TokenResponse:
    """Mint an access/refresh pair and persist the access token in an HttpOnly cookie."""
    token_payload = {"sub": str(user.id), "email": user.email, "role": user.role}
    access_token = create_access_token(token_payload)
    refresh_token = create_refresh_token(token_payload)
    set_auth_cookie(response, access_token)
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new recruiter account",
)
@limiter.limit("5/minute")
async def register(
    request: Request,
    req: RegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """
    Register a new recruiter account, creating company metadata if specified.

    Admin privileges are never granted through public self-registration: even if a
    caller requests ``role="admin"`` the account is created as a recruiter and must
    be promoted by an existing administrator.
    """
    email = str(req.email).lower().strip()

    existing = (
        await db.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists.",
        )

    company_id = None
    if req.company_name and req.company_name.strip():
        company = await _find_or_create_company(db, req.company_name.strip())
        company_id = company.id

    if (req.role or "").lower() == "admin":
        logger.warning(
            "Registration requested admin role for %s; downgraded to recruiter (requires promotion).",
            email,
        )

    user = User(
        email=email,
        full_name=req.full_name.strip(),
        hashed_password=hash_password(req.password),
        role="recruiter",
        company_id=company_id,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)

    logger.info("Registered recruiter account %s", email)
    return _issue_tokens(user, response)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate recruiter/admin credentials and obtain JWT tokens",
)
@limiter.limit("5/minute")
async def login(
    request: Request,
    response: Response,
    req: LoginRequest,
    db: AsyncSession = Depends(get_db),
):
    """Authenticate credentials. Rate-limited to slow down brute-force attempts."""
    email = str(req.email).lower().strip()
    user = (
        await db.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()

    # Always run a hash comparison so response timing does not reveal whether an
    # account exists.
    stored_hash = user.hashed_password if user else hash_password("dummy-password-for-timing")
    password_ok = verify_password(req.password, stored_hash)

    if not user or not password_ok:
        logger.info("Failed login attempt for %s", email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive. Please contact system administrator.",
        )

    return _issue_tokens(user, response)


@router.post(
    "/firebase",
    response_model=TokenResponse,
    summary="Authenticate recruiter/admin using a Firebase Google OAuth ID token",
)
@limiter.limit("10/minute")
async def login_with_firebase(
    request: Request,
    response: Response,
    req: FirebaseAuthRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Verify a Firebase Google ID token. Existing users are logged in; new users are
    provisioned as recruiters (never self-provisioned as admins).
    """
    try:
        firebase_user = verify_firebase_token(req.id_token)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        )

    email = str(firebase_user["email"]).lower().strip()
    name = firebase_user.get("name") or email.split("@")[0]

    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()

    if not user:
        company_id = None
        if req.company_name and req.company_name.strip():
            company = await _find_or_create_company(db, req.company_name.strip())
            company_id = company.id

        # OAuth accounts get a random password: they can never log in with a
        # password until one is explicitly set by an admin.
        user = User(
            email=email,
            full_name=name,
            hashed_password=hash_password(secrets.token_urlsafe(32)),
            role="recruiter",
            company_id=company_id,
            is_active=True,
        )
        db.add(user)
        await db.flush()
        await db.refresh(user)
        logger.info("Provisioned OAuth recruiter account %s", email)

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive. Please contact system administrator.",
        )

    return _issue_tokens(user, response)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Issue a new access token using a valid refresh token",
)
@limiter.limit("30/minute")
async def refresh_token_endpoint(
    request: Request,
    req: RefreshTokenRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Exchange a valid refresh token for a rotated access/refresh pair."""
    payload = decode_token(req.refresh_token, expected_type="refresh")

    subject = payload.get("sub")
    try:
        user_id = uuid.UUID(str(subject))
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token payload",
        )

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account inactive or not found",
        )

    return _issue_tokens(user, response)


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get current authenticated user profile",
)
async def get_me(current_user: User = Depends(get_current_user)):
    return UserResponse.model_validate(current_user)


@router.post("/logout", summary="Logout user and clear the authentication cookie")
async def logout(response: Response):
    clear_auth_cookie(response)
    return {"message": "Logged out successfully"}
