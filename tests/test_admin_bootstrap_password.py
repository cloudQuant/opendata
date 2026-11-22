"""Iter4 P0-02: bootstrap admin password resolution and recoverability."""

from __future__ import annotations

import os
import stat
from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import opendata.core.database as database
from opendata.core.security import verify_password
from opendata.models.user import User


@pytest.fixture
async def sqlite_factory(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(database.Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session_maker", factory)
    monkeypatch.setenv("data_dir", str(tmp_path))
    yield factory
    await engine.dispose()


class TestAdminPasswordBootstrap:
    async def test_settings_password_is_honored_without_process_env(
        self, sqlite_factory, monkeypatch
    ):
        """A password supplied via pydantic settings (.env) must be used.

        os.getenv cannot see env_file values, so the bootstrap must read the
        validated settings field rather than only the process environment.
        """
        monkeypatch.delenv("ADMIN_DEFAULT_PASSWORD", raising=False)

        class _Settings:
            admin_default_password = "EnvFileSecret123!"
            data_dir = None

        monkeypatch.setattr(
            "opendata.core.config.settings", _Settings(), raising=False
        )
        # init_db imports settings lazily; patch the name it resolves.
        import opendata.core.config as config_module

        monkeypatch.setattr(config_module, "settings", _Settings())

        await database.init_db()

        async with sqlite_factory() as session:
            admin = (
                await session.execute(select(User).where(User.username == "admin"))
            ).scalar_one()
        assert verify_password("EnvFileSecret123!", admin.hashed_password)

    async def test_generated_password_is_persisted_owner_only(
        self, sqlite_factory, monkeypatch, tmp_path
    ):
        """With no configured password, the generated one is recoverable on disk."""
        monkeypatch.delenv("ADMIN_DEFAULT_PASSWORD", raising=False)

        class _Settings:
            admin_default_password = None
            data_dir = tmp_path

        import opendata.core.config as config_module

        monkeypatch.setattr(config_module, "settings", _Settings())

        await database.init_db()

        secret_file = tmp_path / ".admin_password"
        assert secret_file.exists()
        assert stat.S_IMODE(os.stat(secret_file).st_mode) == 0o600

        persisted = secret_file.read_text(encoding="utf-8")
        async with sqlite_factory() as session:
            admin = (
                await session.execute(select(User).where(User.username == "admin"))
            ).scalar_one()
        assert verify_password(persisted, admin.hashed_password)
