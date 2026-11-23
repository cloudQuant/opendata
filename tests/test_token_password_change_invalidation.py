"""Iter4 AC4-03: tokens pre-dating a password change stop authenticating."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from opendata.core.security import (
    create_access_token,
    create_refresh_token,
    token_predates_password_change,
)


def _payload(token: str) -> dict:
    from opendata.core.security import decode_token

    return decode_token(token)


class TestTokenPredatesPasswordChange:
    def test_no_password_change_keeps_token_valid(self):
        token = create_access_token({"sub": "1"})
        assert token_predates_password_change(_payload(token), None) is False

    def test_token_issued_after_change_is_valid(self):
        token = create_access_token({"sub": "1"})
        changed = datetime.now(timezone.utc) - timedelta(minutes=10)
        assert token_predates_password_change(_payload(token), changed) is False

    def test_token_issued_before_change_is_rejected(self):
        # Token with an iat in the past relative to the change timestamp.
        old_iat = datetime.now(timezone.utc) - timedelta(hours=2)
        changed = datetime.now(timezone.utc) - timedelta(hours=1)
        payload = {"sub": "1", "iat": int(old_iat.timestamp()), "type": "access"}
        assert token_predates_password_change(payload, changed) is True

    def test_legacy_token_without_iat_is_allowed(self):
        # Backward compatibility: tokens minted before iat existed keep working
        # for users that have a password_changed_at value.
        changed = datetime.now(timezone.utc)
        assert token_predates_password_change({"sub": "1"}, changed) is False

    def test_naive_password_changed_at_treated_as_utc(self):
        old_iat = datetime.now(timezone.utc) - timedelta(hours=2)
        changed_naive = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(tzinfo=None)
        payload = {"sub": "1", "iat": int(old_iat.timestamp())}
        assert token_predates_password_change(payload, changed_naive) is True

    def test_new_tokens_carry_iat(self):
        access = _payload(create_access_token({"sub": "7"}))
        refresh = _payload(create_refresh_token({"sub": "7"}))
        assert "iat" in access and "iat" in refresh
