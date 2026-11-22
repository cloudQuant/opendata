"""Iter4 AC4-29: schedule expressions are validated before persistence."""

from __future__ import annotations

import pytest

from opendata.models.task import ScheduleType
from opendata.services.scheduler import validate_schedule_expression


class TestValidateScheduleExpression:
    @pytest.mark.parametrize(
        "schedule_type,expression",
        [
            (ScheduleType.CRON, "0 9 * * 1-5"),
            (ScheduleType.DAILY, "09:30"),
            (ScheduleType.WEEKLY, "0 9 * * 1"),
            (ScheduleType.INTERVAL, "5m"),
            (ScheduleType.INTERVAL, "30s"),
            (ScheduleType.INTERVAL, "2h"),
        ],
    )
    def test_valid_expressions_pass(self, schedule_type, expression):
        validate_schedule_expression(schedule_type, expression)

    @pytest.mark.parametrize(
        "schedule_type,expression",
        [
            (ScheduleType.CRON, "99 99 * * *"),
            (ScheduleType.CRON, "not a cron"),
            (ScheduleType.INTERVAL, "abc"),
            (ScheduleType.INTERVAL, "0m"),
            (ScheduleType.INTERVAL, "-5m"),
            (ScheduleType.CRON, ""),
            (ScheduleType.CRON, None),
        ],
    )
    def test_invalid_expressions_raise(self, schedule_type, expression):
        with pytest.raises(ValueError):
            validate_schedule_expression(schedule_type, expression)
