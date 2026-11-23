"""Iter4 AC4-28: DB connection-test errors must not leak credentials.

The pymysql fallback previously built the URL with an f-string, so reserved
characters in the password broke parsing and SQLAlchemy's ArgumentError
echoed the full URL (including the plaintext password) back to the client.
"""

from __future__ import annotations


from opendata.api import settings as settings_module
from opendata.api.settings import TestConnectionRequest


def _request(**overrides) -> TestConnectionRequest:
    base = {
        "host": "127.0.0.1",
        "port": 3306,
        "database": "db",
        "user": "u",
        "password": "p@ss:word/#secret",
    }
    base.update(overrides)
    return TestConnectionRequest(**base)


async def test_connection_error_never_echoes_password(monkeypatch):
    # Force the SQLAlchemy fallback (aiomysql unavailable) and make connect fail.
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "aiomysql":
            raise ImportError("no aiomysql")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    async def _fail_connect(self):  # noqa: ANN001
        raise RuntimeError("dialect failure mysql+pymysql://u:SECRET@host/db")

    # Patch the engine's connect at the SQLAlchemy layer used inside the impl.
    from sqlalchemy.pool import QueuePool

    monkeypatch.setattr(QueuePool, "connect", _fail_connect, raising=False)

    response = await settings_module._test_connection_impl(_request())

    assert response.success is False
    assert "p@ss:word/#secret" not in response.message
    assert "SECRET" not in response.message
    assert "mysql+pymysql" not in response.message


def test_url_create_escapes_reserved_password_characters():
    from sqlalchemy.engine import URL

    url = URL.create(
        drivername="mysql+pymysql",
        username="u",
        password="p@ss:word/#secret",
        host="127.0.0.1",
        port=3306,
        database="db",
    )
    rendered = url.render_as_string(hide_password=False)
    # Reserved characters are percent-encoded, so the raw password is not inline.
    assert "p@ss:word/#secret" not in rendered
    assert "%" in rendered
    # The credential still round-trips through the URL object.
    assert url.password == "p@ss:word/#secret"
