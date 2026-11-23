"""Iter4 AC4-31: Python 3.10-compatible canonical datetime parsing.

``datetime.fromisoformat`` only accepts a trailing ``Z`` since Python 3.11,
but this project targets 3.10. Source-policy timestamps (e.g. ``expires_at``)
are intentionally written with a ``Z`` suffix and must parse on 3.10 instead
of raising ValueError and rejecting the whole policy document.
"""

from __future__ import annotations

from datetime import timezone

import pytest

from opendata.data.source_policy import _parse_canonical_aware_datetime


def test_z_suffix_utc_timestamp_parses():
    parsed = _parse_canonical_aware_datetime("2026-11-20T08:30:00Z")
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timezone.utc.utcoffset(parsed)
    assert parsed.year == 2026 and parsed.month == 11 and parsed.day == 20


def test_explicit_offset_still_parses():
    parsed = _parse_canonical_aware_datetime("2026-11-20T08:30:00+00:00")
    assert parsed.tzinfo is not None


def test_z_with_fractional_seconds_parses():
    parsed = _parse_canonical_aware_datetime("2026-11-20T08:30:00.123456Z")
    assert parsed.microsecond == 123456


@pytest.mark.parametrize(
    "bad",
    [
        "2026-11-20T08:30:00",  # naive: canonical form requires an offset
        "not-a-timestamp",
        "2026-11-20 08:30:00Z",  # separator must be 'T'
    ],
)
def test_non_canonical_inputs_are_rejected(bad):
    with pytest.raises(ValueError):
        _parse_canonical_aware_datetime(bad)
