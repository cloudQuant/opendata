"""Iter4 regression: a non-numeric JWT ``sub`` must fail closed as 401.

The token is signature-verified but its claims are not schema-validated, so a
structurally valid token carrying a non-integer ``sub`` previously raised
ValueError/TypeError from ``int(user_id)`` and surfaced as an HTTP 500.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from opendata.api import dependencies as deps


class _DummyResult:
    def scalar_one_or_none(self):  # pragma: no cover - must not reach the DB
        pytest.fail("non-numeric sub must be rejected before any DB query")


class _DummySession:
    async def execute(self, *args, **kwargs):  # pragma: no cover
        pytest.fail("non-numeric sub must be rejected before any DB query")


def _credentials() -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials="token")


@pytest.mark.parametrize("bad_sub", ["not-an-int", "12abc", None, ["1"]])
async def test_non_numeric_sub_returns_401(monkeypatch, bad_sub):
    def _fake_verify(token, token_type):  # noqa: ARG001
        return {"sub": bad_sub, "type": "access"}

    monkeypatch.setattr(deps, "verify_token", _fake_verify)

    with pytest.raises(HTTPException) as exc:
        await deps.get_current_user(_credentials(), _DummySession())

    assert exc.value.status_code == 401


async def test_numeric_sub_reaches_the_user_query(monkeypatch):
    """A well-formed numeric sub proceeds past parsing to the user lookup."""
    def _fake_verify(token, token_type):  # noqa: ARG001
        return {"sub": "42", "type": "access"}

    monkeypatch.setattr(deps, "verify_token", _fake_verify)

    class _Result:
        def scalar_one_or_none(self):
            return None  # no user -> the dependency then raises 401 "User not found"

    class _Session:
        async def execute(self, *args, **kwargs):
            return _Result()

    with pytest.raises(HTTPException) as exc:
        await deps.get_current_user(_credentials(), _Session())
    assert exc.value.status_code == 401
