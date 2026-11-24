"""Iter4 AC4-32: real cooperative cancellation persists CANCELLED."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from opendata.models.task import TaskExecution, TaskStatus
from opendata.services.data_acquisition import DataAcquisitionService


def _mock_session(execution: TaskExecution):
    """Session that returns the interface, then the execution, and tracks writes."""
    session = AsyncMock()

    interface_result = MagicMock()
    interface_result.scalar_one_or_none.return_value = MagicMock(name="iface")

    exec_result = MagicMock()
    exec_result.scalar_one_or_none.return_value = execution

    # First execute(): interface lookup; second: execution lookup; the
    # CancelledError path uses db.get(...) for the reload.
    session.execute.side_effect = [interface_result, exec_result]
    session.get = AsyncMock(return_value=execution)
    session.rollback = AsyncMock()
    session.commit = AsyncMock()
    return session


async def test_cancelled_download_is_persisted_and_re_raised():
    service = DataAcquisitionService()
    execution = MagicMock(spec=TaskExecution)
    execution.status = TaskStatus.RUNNING
    execution.id = 5

    db = _mock_session(execution)
    data_db = AsyncMock()

    # Force cancellation as soon as the fetch phase begins.
    async def _raise_cancelled(*args, **kwargs):
        raise asyncio.CancelledError()

    service._fetch_interface_data = _raise_cancelled

    with pytest.raises(asyncio.CancelledError):
        await service.execute_download(
            execution_id=5,
            interface_id=1,
            parameters={},
            db=db,
            data_db=data_db,
        )

    # The status must be CANCELLED (not COMPLETED/FAILED) and committed.
    assert execution.status == TaskStatus.CANCELLED
    assert execution.end_time is not None
    db.commit.assert_awaited()


async def test_cancelled_terminal_execution_is_not_overwritten():
    service = DataAcquisitionService()
    # The working instance moves to RUNNING, but a fresh reload (db.get) shows
    # the row already reached a terminal COMPLETED state.
    execution = MagicMock(spec=TaskExecution)
    execution.status = TaskStatus.RUNNING
    execution.id = 6
    terminal = MagicMock(spec=TaskExecution)
    terminal.status = TaskStatus.COMPLETED

    db = _mock_session(execution)
    db.get = AsyncMock(return_value=terminal)
    data_db = AsyncMock()

    async def _raise_cancelled(*args, **kwargs):
        raise asyncio.CancelledError()

    service._fetch_interface_data = _raise_cancelled

    with pytest.raises(asyncio.CancelledError):
        await service.execute_download(6, 1, {}, db, data_db=data_db)

    # A terminal COMPLETED row is preserved, never downgraded to CANCELLED.
    assert terminal.status == TaskStatus.COMPLETED
