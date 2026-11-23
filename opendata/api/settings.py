"""
Database settings API endpoints.

Provides endpoints for managing database connection configurations.
"""

import re
from pathlib import Path

from fastapi import APIRouter, Depends
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from opendata.api.dependencies import get_current_admin_user
from opendata.core.config import settings
from opendata.core.database import get_db
from opendata.models.user import User

router = APIRouter()


def _update_env_file(env_path: Path | str, updates: dict[str, str]) -> None:
    """Update or create entries in a .env file.

    Reads the existing file, replaces matching KEY=value lines, appends new
    keys, and writes back atomically (temp file + ``os.replace``) with 0600
    permissions. Values are validated to reject newline/control-character
    injection, which could otherwise append arbitrary ``KEY=value`` entries
    or corrupt parsing (``#`` truncation) (P0-10).
    """
    path = Path(env_path)
    env_key_pattern = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
    for key, value in updates.items():
        if not env_key_pattern.match(key):
            raise ValueError(f"invalid environment variable name: {key!r}")
        # A newline/CR lets a value inject extra KEY=value lines; other control
        # characters make the file unparseable. Reject them outright.
        if any(ch in value for ch in ("\n", "\r")) or any(
            ord(ch) < 0x20 for ch in value
        ):
            raise ValueError(f"value for {key} contains illegal control characters")

    lines: list[str] = []
    updated_keys: set[str] = set()

    if path.exists():
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)

    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                new_lines.append(f"{key}={updates[key]}\n")
                updated_keys.add(key)
                continue
        new_lines.append(line if line.endswith("\n") else line + "\n")

    # Append any keys not already in the file
    for key, value in updates.items():
        if key not in updated_keys:
            new_lines.append(f"{key}={value}\n")

    # Atomic write: render to a temp file in the same directory, then rename so
    # readers never observe a half-written .env, and restrict permissions.
    import os
    import tempfile

    directory = path.parent if path.parent != Path("") else Path(".")
    directory.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            tmp.write("".join(new_lines))
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except BaseException:
        # Clean up the temp file on any failure before propagating.
        try:
            os.unlink(tmp_name)
        except OSError as cleanup_error:
            # The original error is more important than the cleanup failure.
            logger.debug("Could not remove temp env file {}: {}", tmp_name, cleanup_error)
        raise


class DatabaseConfigResponse(BaseModel):
    """Database configuration response (without password)."""

    host: str
    port: int
    database: str
    user: str
    is_warehouse: bool = False


class DatabaseConfigRequest(BaseModel):
    """Database configuration update request."""

    host: str = Field(..., min_length=1, max_length=255)
    port: int = Field(..., ge=1, le=65535)
    database: str = Field(..., min_length=1, max_length=100)
    user: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=255)
    is_warehouse: bool = False


class TestConnectionRequest(BaseModel):
    """Database connection test request."""

    host: str = Field(..., min_length=1, max_length=255)
    port: int = Field(..., ge=1, le=65535)
    database: str = Field(..., min_length=1, max_length=100)
    user: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=255)


class TestConnectionResponse(BaseModel):
    """Database connection test response."""

    success: bool
    message: str


@router.get(
    "/database",
)
async def get_database_config(
    current_admin: User = Depends(get_current_admin_user),
) -> DatabaseConfigResponse:
    """
    Get current database configuration (without password).

    Requires admin privileges.
    """
    return DatabaseConfigResponse(
        host=settings.mysql_host,
        port=settings.mysql_port,
        database=settings.mysql_database,
        user=settings.mysql_user,
        is_warehouse=False,
    )


@router.get(
    "/database/warehouse",
)
async def get_warehouse_config(
    current_admin: User = Depends(get_current_admin_user),
) -> DatabaseConfigResponse:
    """
    Get data warehouse database configuration (without password).

    Requires admin privileges.
    """
    return DatabaseConfigResponse(
        host=settings.data_mysql_host or settings.mysql_host,
        port=settings.data_mysql_port or settings.mysql_port,
        database=settings.data_mysql_database or settings.mysql_database,
        user=settings.data_mysql_user or settings.mysql_user,
        is_warehouse=True,
    )


def _sanitize_connection_error(exc: Exception, request: TestConnectionRequest) -> str:
    """Build a diagnostic message that never carries the credential or URL.

    Driver/SQLAlchemy errors can embed the full connection string (including
    the plaintext password), so strip the password and any URL-like fragment
    before returning text to the client (OCR settings.py:169).
    """
    text = str(exc)
    password = getattr(request, "password", None)
    if password:
        text = text.replace(password, "***")
    # Remove scheme://user:pass@... URL fragments if a driver echoes one.
    text = re.sub(r"[a-zA-Z][\w+.-]*://[^\s'\"]+", "<connection-url>", text)
    return f"数据库连接失败: {text}" if text else "数据库连接失败，请检查主机、端口、账号与密码"


async def _test_connection_impl(request: TestConnectionRequest) -> TestConnectionResponse:
    """Shared implementation for database connection tests."""
    try:
        import aiomysql

        conn = await aiomysql.connect(
            host=request.host,
            port=request.port,
            user=request.user,
            password=request.password,
            db=request.database,
            connect_timeout=5,
        )
        try:
            async with conn.cursor() as cursor:
                await cursor.execute("SELECT 1")
                result = await cursor.fetchone()

            if result and result[0] == 1:
                return TestConnectionResponse(
                    success=True,
                    message="数据库连接成功",
                )
            return TestConnectionResponse(
                success=False,
                message="数据库连接异常",
            )
        finally:
            conn.close()

    except ImportError:
        # aiomysql not available, try with SQLAlchemy
        try:
            from sqlalchemy import create_engine
            from sqlalchemy.engine import URL
            from sqlalchemy.pool import QueuePool

            # Build the URL via URL.create so reserved characters in the
            # password/user/database are percent-encoded. A raw f-string would
            # both fail parsing and leak the plaintext password inside the
            # resulting ArgumentError message (OCR settings.py:169).
            url = URL.create(
                drivername="mysql+pymysql",
                username=request.user,
                password=request.password,
                host=request.host,
                port=request.port,
                database=request.database,
            )
            engine = create_engine(
                url,
                poolclass=QueuePool,
                pool_size=1,
                max_overflow=0,
            )

            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))

            return TestConnectionResponse(
                success=True,
                message="数据库连接成功",
            )

        except Exception as exc:
            # Never echo the raw driver exception: SQLAlchemy URL errors can
            # embed the full connection string, including the plaintext password.
            logger.exception("Database connection test failed")
            return TestConnectionResponse(
                success=False,
                message=_sanitize_connection_error(exc, request),
            )

    except Exception as exc:
        logger.exception("Database connection test failed")
        return TestConnectionResponse(
            success=False,
            message=_sanitize_connection_error(exc, request),
        )


@router.post("/database/test")
async def test_database_connection(
    request: TestConnectionRequest,
    current_admin: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
) -> TestConnectionResponse:
    """
    Test database connection with provided credentials.

    Requires admin privileges.
    """
    _ = db  # Unused; kept for API consistency
    return await _test_connection_impl(request)


@router.post("/database/warehouse/test")
async def test_warehouse_connection(
    request: TestConnectionRequest,
    current_admin: User = Depends(get_current_admin_user),
) -> TestConnectionResponse:
    """
    Test data warehouse database connection with provided credentials.

    Requires admin privileges.
    """
    return await _test_connection_impl(request)


@router.put(
    "/database",
)
async def update_database_config(
    request: DatabaseConfigRequest,
    current_admin: User = Depends(get_current_admin_user),
) -> DatabaseConfigResponse:
    """
    Update database configuration.

    Note: This will update environment variables and requires service restart.

    Requires admin privileges.
    """
    # Determine which env keys to update
    if request.is_warehouse:
        env_updates = {
            "DATA_MYSQL_HOST": request.host,
            "DATA_MYSQL_PORT": str(request.port),
            "DATA_MYSQL_DATABASE": request.database,
            "DATA_MYSQL_USER": request.user,
            "DATA_MYSQL_PASSWORD": request.password,
        }
    else:
        env_updates = {
            "MYSQL_HOST": request.host,
            "MYSQL_PORT": str(request.port),
            "MYSQL_DATABASE": request.database,
            "MYSQL_USER": request.user,
            "MYSQL_PASSWORD": request.password,
        }

    # Audit log
    db_type = "warehouse" if request.is_warehouse else "main"
    logger.warning(
        f"[AUDIT] Admin '{current_admin.username}' (id={current_admin.id}) "
        f"updated {db_type} database config: host={request.host}, port={request.port}, "
        f"database={request.database}, user={request.user}"
    )

    # Persist to .env file
    env_path = Path(__file__).resolve().parent.parent.parent / ".env"
    _update_env_file(env_path, env_updates)

    return DatabaseConfigResponse(
        host=request.host,
        port=request.port,
        database=request.database,
        user=request.user,
        is_warehouse=request.is_warehouse,
    )
