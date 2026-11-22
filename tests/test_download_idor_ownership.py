"""Iter4 P0-06: manual download executions are owner/admin authorized."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from opendata.core.security import hash_password
from opendata.models.task import ScheduledTask, ScheduleType, TaskExecution, TaskStatus
from opendata.models.user import User, UserRole


async def _user(db, email, role=UserRole.USER):
    u = User(
        username=email.split("@")[0],
        email=email,
        hashed_password=hash_password("P!ssword1"),
        role=role,
        is_active=True,
    )
    db.add(u)
    await db.commit()
    await db.refresh(u)
    return u


async def _execution(db, *, operator_id):
    task = ScheduledTask(
        name="T",
        user_id=operator_id or 1,
        script_id="ds",
        schedule_type=ScheduleType.CRON,
        schedule_expression="0 8 * * *",
        parameters={},
    )
    db.add(task)
    await db.flush()
    e = TaskExecution(
        execution_id="dl_idor",
        task_id=task.id,
        script_id="ds",
        status=TaskStatus.COMPLETED,
        retry_count=0,
        operator_id=operator_id,
    )
    db.add(e)
    await db.commit()
    await db.refresh(e)
    return e


class TestDownloadOwnership:
    @pytest.mark.asyncio
    async def test_owner_can_read_status_and_result(self, test_db):
        from opendata.api.data import get_download_progress, get_download_result

        owner = await _user(test_db, "owner@example.com")
        execution = await _execution(test_db, operator_id=owner.id)

        progress = await get_download_progress(
            execution_id=execution.id, current_user=owner, db=test_db
        )
        assert progress.status == "completed"
        result = await get_download_result(
            execution_id=execution.id, current_user=owner, db=test_db
        )
        assert result is not None

    @pytest.mark.asyncio
    async def test_other_user_is_forbidden(self, test_db):
        from opendata.api.data import get_download_progress, get_download_result

        owner = await _user(test_db, "owner2@example.com")
        other = await _user(test_db, "intruder@example.com")
        execution = await _execution(test_db, operator_id=owner.id)

        with pytest.raises(HTTPException) as exc:
            await get_download_progress(
                execution_id=execution.id, current_user=other, db=test_db
            )
        assert exc.value.status_code == 403

        with pytest.raises(HTTPException) as exc:
            await get_download_result(
                execution_id=execution.id, current_user=other, db=test_db
            )
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_admin_can_read_any_execution(self, test_db):
        from opendata.api.data import get_download_progress

        owner = await _user(test_db, "owner3@example.com")
        admin = await _user(test_db, "root@example.com", role=UserRole.ADMIN)
        execution = await _execution(test_db, operator_id=owner.id)

        progress = await get_download_progress(
            execution_id=execution.id, current_user=admin, db=test_db
        )
        assert progress.status == "completed"
