"""Iter4: coverage read isolation must apply on the execution_options connection."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from opendata.pipeline.publication_store import (
    CoverageSnapshotConsistencyError,
    _begin_coverage_read_transaction,
)


class _Dialect:
    def __init__(self, name: str) -> None:
        self.name = name


def test_mysql_isolation_starts_transaction_on_returned_connection() -> None:
    original = MagicMock()
    original.dialect = _Dialect("mysql")

    isolated = MagicMock()
    isolated.begin.return_value = "TX"
    original.execution_options.return_value = isolated

    result = _begin_coverage_read_transaction(original)

    # The isolation level is requested on the original connection...
    original.execution_options.assert_called_once_with(
        isolation_level="REPEATABLE READ"
    )
    # ...but the transaction must start on the NEW connection object that
    # actually carries the option, not the original.
    isolated.begin.assert_called_once_with()
    original.begin.assert_not_called()
    assert result == "TX"


def test_postgresql_uses_same_returned_connection_pattern() -> None:
    original = MagicMock()
    original.dialect = _Dialect("postgresql")
    isolated = MagicMock()
    isolated.begin.return_value = "PGTX"
    original.execution_options.return_value = isolated

    assert _begin_coverage_read_transaction(original) == "PGTX"
    isolated.begin.assert_called_once_with()


def test_unsupported_dialect_fails_closed() -> None:
    connection = MagicMock()
    connection.dialect = _Dialect("oracle")
    with pytest.raises(CoverageSnapshotConsistencyError):
        _begin_coverage_read_transaction(connection)
