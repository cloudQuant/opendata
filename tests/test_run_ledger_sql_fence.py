"""Iter4: SQL fence semicolon check ignores comments but blocks multi-statement."""

from __future__ import annotations

import pytest

from opendata.pipeline.run_ledger import (
    RunTransactionBoundaryError,
    _CallbackTransactionGuard,
)


def _guard() -> _CallbackTransactionGuard:
    # The reject callback never touches the connection for its text checks.
    return _CallbackTransactionGuard(connection=None)  # type: ignore[arg-type]


def test_semicolon_inside_leading_comment_is_not_flagged() -> None:
    guard = _guard()
    # A leading comment mentioning ';' then a single valid INSERT must pass
    # the multi-statement check (it later validates the keyword).
    statement = "-- note; semicolon in comment\nINSERT INTO t (a) VALUES (1)"
    try:
        guard._reject_transaction_sql(None, None, statement, (), None, False)
    except RunTransactionBoundaryError as exc:  # pragma: no cover - keyword path
        pytest.fail(f"comment semicolon wrongly rejected: {exc}")


def test_real_multi_statement_sql_is_rejected() -> None:
    guard = _guard()
    with pytest.raises(RunTransactionBoundaryError, match="multi-statement"):
        guard._reject_transaction_sql(
            None, None, "INSERT INTO t (a) VALUES (1); DROP TABLE t", (), None, False
        )


def test_trailing_semicolon_still_treated_as_separator() -> None:
    guard = _guard()
    with pytest.raises(RunTransactionBoundaryError, match="multi-statement"):
        guard._reject_transaction_sql(
            None, None, "INSERT INTO t (a) VALUES (1);", (), None, False
        )
