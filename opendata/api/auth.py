"""Authentication API routes.

Provides endpoints for user registration, login, token refresh, and logout.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from opendata.api.dependencies import CurrentUser, get_db
from opendata.api.rate_limit import rate_limit
from opendata.api.schemas import (
    APIResponse,
    ErrorResponse,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
)
from opendata.core.config import settings
from opendata.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    token_predates_password_change,
    verify_password,
    verify_token,
)
from opendata.core.token_blacklist import token_blacklist
from opendata.models.user import User, UserRole
from opendata.utils.constants import MAX_USERNAME_GENERATION_ATTEMPTS

router = APIRouter()

# Detection of accounts still on the shipped default; this literal is not a credential.
DEFAULT_PASSWORD = "admin123"  # noqa: S105  # nosec B105  # detector literal: verify_password() compares it to flag accounts on the shipped default


class ChangePasswordRequest(BaseModel):
    """Request model for password change."""

    old_password: str
    new_password: str


async def _register_payload(request: RegisterRequest, db: AsyncSession) -> APIResponse:
    """Register a new user account from its JSON payload.

    Creates a new user with regular user role.
    """
    # Normalize email to lowercase
    email = request.email.lower()

    # Check if email already exists
    result = await db.execute(select(User).where(User.email == email))
    if result.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )

    # Generate username from email (part before @)
    base_username = email.split("@")[0][:46]  # Max length 50, leave room for counter
    username = base_username
    counter = 1

    while counter <= MAX_USERNAME_GENERATION_ATTEMPTS:
        result = await db.execute(select(User).where(User.username == username))
        if result.scalar_one_or_none() is None:
            break
        username = f"{base_username}{counter}"
        counter += 1

    if counter > MAX_USERNAME_GENERATION_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to generate unique username. Please contact support.",
        )

    # Create new user
    user = User(
        username=username,
        email=email,  # Use normalized email
        hashed_password=hash_password(request.password),
        role=UserRole.USER,
        is_active=True,
    )

    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        # The pre-check above is a best-effort uniqueness probe; two concurrent
        # registrations can both pass it before either commits, at which point the
        # DB unique constraint on email/username rejects the loser. Surface that
        # as 400 instead of an unhandled 500 (P0-11).
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email or username already registered",
        ) from None
    await db.refresh(user)

    # Create tokens
    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    refresh_token = create_refresh_token(data={"sub": str(user.id)})

    return APIResponse(
        success=True,
        message="注册成功",
        data={
            "user_id": user.id,
            "email": user.email,
            "access_token": access_token,
            "refresh_token": refresh_token,
        },
    )


@router.post(
    "/register",
    response_model=APIResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse, "description": "Bad Request (email exists, validation)"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
)
@rate_limit("5/minute")
async def register(
    request: Request,
    payload: RegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> APIResponse:
    """Register a new user account.

    Creates a new user with regular user role.
    """
    return await _register_payload(payload, db)


register.__original_func__ = _register_payload  # type: ignore[attr-defined]


async def _login_payload(request: LoginRequest, db: AsyncSession) -> APIResponse:
    """Authenticate from a login JSON payload and return tokens."""
    email = request.email.lower()

    result = await db.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()

    if user is None or not verify_password(request.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="邮箱或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is disabled",
        )

    user.last_login = datetime.now(timezone.utc)
    await db.commit()

    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    refresh_token = create_refresh_token(data={"sub": str(user.id)})

    require_password_change = False
    if settings.is_production and (
        user.password_changed_at is None or verify_password(DEFAULT_PASSWORD, user.hashed_password)
    ):
        require_password_change = True

    return APIResponse(
        success=True,
        message="登录成功",
        data={
            "access_token": access_token,
            "refresh_token": refresh_token,
            "require_password_change": require_password_change,
            "user": {
                "user_id": user.id,
                "email": user.email,
                "role": user.role.value,
                "created_at": user.created_at.isoformat(),
                "updated_at": user.updated_at.isoformat() if user.updated_at else None,
            },
        },
    )


@router.post(
    "/login",
    response_model=APIResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Invalid credentials"},
        403: {"model": ErrorResponse, "description": "Account disabled"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
)
@rate_limit("10/minute")
async def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> APIResponse:
    """Authenticate user and return access token.

    Validates credentials and returns JWT access token for authentication.
    """
    return await _login_payload(payload, db)


login.__original_func__ = _login_payload  # type: ignore[attr-defined]


@router.post(
    "/refresh",
    response_model=APIResponse,
    responses={401: {"model": ErrorResponse, "description": "Invalid or expired refresh token"}},
)
async def refresh_token(
    request: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db),
) -> APIResponse:
    """Refresh access token using refresh token.

    Validates refresh token and returns new access token.
    """
    # token_type is a JWT kind discriminator ("access"/"refresh"), not a secret.
    payload = verify_token(request.refresh_token, token_type="refresh")  # noqa: S106  # nosec B106  # token_type is a JWT kind label checked against payload['type'], not a credential

    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    # A refresh token that was rotated (logout/previous refresh) must not be
    # reusable. Without this check a leaked refresh token minted access tokens
    # for its whole lifetime even after logout (P0-05).
    if token_blacklist.is_revoked(request.refresh_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )
    result = await db.execute(select(User).where(User.id == int(user_id)))
    user = result.scalar_one_or_none()

    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )

    # A refresh token issued before the latest password change must not mint
    # new access tokens (AC4-03 password-change invalidation).
    if token_predates_password_change(payload, user.password_changed_at):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token invalidated by password change",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Rotate: revoke the presented refresh token so it cannot be replayed, then
    # issue a fresh pair. Blacklist TTL follows the old token's own expiry.
    old_exp = payload.get("exp")
    token_blacklist.revoke(request.refresh_token, expires_at=old_exp)

    # Create new access token
    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    new_refresh_token = create_refresh_token(data={"sub": str(user.id)})

    return APIResponse(
        success=True,
        message="Token refreshed",
        data={
            "access_token": access_token,
            "refresh_token": new_refresh_token,
        },
    )


@router.post(
    "/logout",
    response_model=APIResponse,
    responses={401: {"model": ErrorResponse, "description": "Not authenticated"}},
)
async def logout(
    current_user: CurrentUser,
    credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer()),
    body: LogoutRequest | None = None,
) -> APIResponse:
    """Logout current user.

    Revokes the current access token so it cannot be reused. When the client
    also presents its refresh token in the body, that is revoked too, closing
    the whole session rather than leaving a long-lived refresh token valid.
    """
    token = credentials.credentials
    payload = decode_token(token)
    # Use token expiry for blacklist auto-cleanup
    expires_at = payload.get("exp") if payload else None
    token_blacklist.revoke(token, expires_at=expires_at)

    if body and body.refresh_token:
        refresh_payload = decode_token(body.refresh_token)
        refresh_exp = refresh_payload.get("exp") if refresh_payload else None
        token_blacklist.revoke(body.refresh_token, expires_at=refresh_exp)

    return APIResponse(
        success=True,
        message="Logout successful",
    )


@router.get(
    "/me",
    response_model=APIResponse,
    responses={401: {"model": ErrorResponse, "description": "Not authenticated"}},
)
async def get_current_user_info(
    current_user: CurrentUser,
) -> APIResponse:
    """Get current user information.

    Returns the authenticated user's profile information.
    """
    return APIResponse(
        success=True,
        data={
            "user_id": current_user.id,
            "email": current_user.email,
            "role": current_user.role.value,
            "is_active": current_user.is_active,
            "created_at": current_user.created_at.isoformat(),
            "updated_at": current_user.updated_at.isoformat() if current_user.updated_at else None,
        },
    )


@router.post(
    "/change-password",
    response_model=APIResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid old password"},
        401: {"model": ErrorResponse, "description": "Not authenticated"},
    },
)
async def change_password(
    request: ChangePasswordRequest,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> APIResponse:
    """Change user password.

    Validates old password and updates to new password.
    In production, forces password change if using default password.
    """
    result = await db.execute(select(User).where(User.id == current_user.id))
    user = result.scalar_one_or_none()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    if not verify_password(request.old_password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="旧密码错误",
        )

    if len(request.new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="新密码长度至少为8位",
        )

    if request.new_password == request.old_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="新密码不能与旧密码相同",
        )

    user.hashed_password = hash_password(request.new_password)
    user.password_changed_at = datetime.now(timezone.utc)
    await db.commit()

    return APIResponse(
        success=True,
        message="密码修改成功",
    )
