"""Security utilities for authentication and authorization.

Provides password hashing, JWT token creation/verification, and permission checking.
"""

from datetime import datetime, timedelta, timezone
from time import time
from typing import Any
from uuid import uuid4

import bcrypt
import jwt
from jwt.exceptions import PyJWTError
from loguru import logger

from opendata.core.config import settings
from opendata.models.user import UserRole


def hash_password(password: str) -> str:
    """Hash a password using bcrypt.

    Args:
        password: Plain text password

    Returns:
        Hashed password
    """
    # Bcrypt has a 72-byte limit, truncate if necessary
    password_bytes = password.encode("utf-8")
    if len(password_bytes) > 72:
        password_bytes = password_bytes[:72]
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password_bytes, salt)
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash.

    Args:
        plain_password: Plain text password to verify
        hashed_password: Hashed password to compare against

    Returns:
        True if password matches, False otherwise
    """
    # Bcrypt has a 72-byte limit, truncate if necessary
    password_bytes = plain_password.encode("utf-8")
    if len(password_bytes) > 72:
        password_bytes = password_bytes[:72]
    hashed_bytes = hashed_password.encode("utf-8")
    return bcrypt.checkpw(password_bytes, hashed_bytes)


def create_access_token(
    data: dict[str, Any],
    expires_delta: timedelta | None = None,
) -> str:
    """Create a JWT access token.

    Args:
        data: Data to encode in the token (typically user_id, email, etc.)
        expires_delta: Optional custom expiration time

    Returns:
        Encoded JWT token
    """
    to_encode = data.copy()

    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(
            minutes=settings.access_token_expire_minutes
        )

    to_encode.update(
        {
            "exp": expire,
            "iat": time(),
            "type": "access",
        }
    )

    # PyJWT returns str directly (no need for .decode())
    return jwt.encode(
        to_encode,
        settings.secret_key,
        algorithm=settings.algorithm,
    )


def create_refresh_token(
    data: dict[str, Any],
    expires_delta: timedelta | None = None,
) -> str:
    """Create a JWT refresh token.

    Args:
        data: Data to encode in the token (typically user_id)
        expires_delta: Optional custom expiration time

    Returns:
        Encoded JWT refresh token
    """
    to_encode = data.copy()

    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)

    to_encode.update(
        {
            "exp": expire,
            "iat": time(),
            "type": "refresh",
            # Unique per issuance so rotation produces a distinct token: the
            # blacklist hashes the whole token, so without jti rotating would
            # yield an identical token and revoking the old one killed the new
            # one too (P0-05).
            "jti": uuid4().hex,
        }
    )

    return jwt.encode(
        to_encode,
        settings.secret_key,
        algorithm=settings.algorithm,
    )


def decode_token(token: str) -> dict[str, Any] | None:
    """Decode and verify a JWT token.

    Args:
        token: JWT token to decode

    Returns:
        Decoded token payload or None if invalid
    """
    try:
        # Annotated intermediate: pyjwt 2.10 stubs declare decode() as
        # returning Any (needing an ignore here), while 2.14+ returns
        # dict[str, Any] (making that ignore "unused"). The annotation is
        # correct under both, keeping mypy counts stable across versions.
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.algorithm],
        )
        return payload
    except PyJWTError as e:
        logger.warning(f"Token decode failed: {e}")
        return None


# "token_type" is a label of which JWT kind is expected ("access"/"refresh"),
# not a secret; the S107/B107 name pattern match is a false positive.
def verify_token(token: str, token_type: str = "access") -> dict[str, Any] | None:  # noqa: S107  # nosec B107  # default is the expected JWT type label compared to payload['type'], never a secret
    """Verify and decode a JWT token of specific type.

    Args:
        token: JWT token to verify
        token_type: Expected token type ("access" or "refresh")

    Returns:
        Decoded token payload or None if invalid/expired
    """
    payload = decode_token(token)
    if payload is None:
        return None

    if payload.get("type") != token_type:
        logger.warning(f"Token type mismatch: expected {token_type}, got {payload.get('type')}")
        return None

    return payload


def token_predates_password_change(
    payload: dict[str, Any], password_changed_at: datetime | None
) -> bool:
    """Return True if a token was issued before the user's last password change.

    Tokens carry an ``iat`` (issued-at, epoch seconds via PyJWT). After a
    password change, tokens issued earlier must no longer authenticate. Tokens
    without ``iat`` (legacy) and users that never changed their password are
    allowed, preserving backward compatibility.
    """
    if password_changed_at is None:
        return False
    iat = payload.get("iat")
    if iat is None:
        return False
    changed = password_changed_at
    if changed.tzinfo is None:
        changed = changed.replace(tzinfo=timezone.utc)
    # iat is an epoch value (integer or fractional seconds per RFC 7519).
    return float(iat) < changed.timestamp()


class PermissionChecker:
    """Permission checker for user authorization.

    Supports role-based and ownership-based access control.
    """

    @staticmethod
    def is_admin(user_role: UserRole | str) -> bool:
        """Check if user has admin role."""
        if isinstance(user_role, str):
            return user_role == UserRole.ADMIN.value
        return user_role == UserRole.ADMIN

    @staticmethod
    def can_access_owned_resource(
        user_id: int,
        resource_owner_id: int,
        is_admin: bool,
    ) -> bool:
        """Quick check: admin or owner."""
        return is_admin or user_id == resource_owner_id

    @staticmethod
    def can_access_resource(
        user_role: UserRole | str, user_id: int, resource_owner_id: int
    ) -> bool:
        """Check if user can access a resource.

        Admins can access any resource. Regular users can only
        access their own resources.

        Args:
            user_role: User's role
            user_id: User's ID
            resource_owner_id: ID of the resource owner

        Returns:
            True if user can access resource, False otherwise
        """
        if PermissionChecker.is_admin(user_role):
            return True
        return user_id == resource_owner_id

    @staticmethod
    def can_modify_user(
        current_user_role: UserRole | str, current_user_id: int, target_user_id: int
    ) -> bool:
        """Check if current user can modify target user.

        Only admins can modify other users. Users can modify themselves.

        Args:
            current_user_role: Current user's role
            current_user_id: Current user's ID
            target_user_id: ID of user to modify

        Returns:
            True if modification is allowed, False otherwise
        """
        if PermissionChecker.is_admin(current_user_role):
            return True
        return current_user_id == target_user_id
