"""Iter4: corrupt stored publication rows fail with the domain error."""

from __future__ import annotations

import pytest

from opendata.pipeline.publication_store import (
    SnapshotError,
    _published_record_from_row,
)


def _row(record_json: object) -> dict:
    return {
        "dataset_id": "ds",
        "business_key": "k",
        "revision": 1,
        "publication_id": "pub",
        "publication_sequence": 1,
        "business_date": None,
        "event_at": None,
        "observed_at": None,
        "source_published_at": None,
        "available_at": None,
        "record_json": record_json,
        "record_hash": "h",
    }


def test_valid_record_json_parses() -> None:
    record = _published_record_from_row(_row('{"a":1}'))
    assert record.payload == {"a": 1}


def test_corrupt_record_json_raises_snapshot_error() -> None:
    with pytest.raises(SnapshotError, match="valid JSON"):
        _published_record_from_row(_row("{not-json"))


def test_non_text_record_json_raises_snapshot_error() -> None:
    with pytest.raises(SnapshotError, match="valid JSON"):
        _published_record_from_row(_row(None))
