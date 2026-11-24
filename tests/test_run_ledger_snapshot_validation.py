"""Iter4: run_ledger snapshot validation hardening (OCR follow-up)."""

from __future__ import annotations

import pytest

from opendata.pipeline.run_ledger import _validate_snapshot


def test_valid_snapshot_passes() -> None:
    # Canonical encoding: sorted keys, no whitespace, object at top level.
    _validate_snapshot('{"a":1,"b":[true,null]}')


def test_non_canonical_encoding_rejected() -> None:
    with pytest.raises(ValueError, match="canonical JSON"):
        _validate_snapshot('{"a": 1, "b": [true, null]}')


def test_invalid_json_raises_value_error() -> None:
    with pytest.raises(ValueError, match="valid JSON"):
        _validate_snapshot("{not json}")


def test_duplicate_keys_rejected() -> None:
    with pytest.raises(ValueError):
        _validate_snapshot('{"k":1,"k":2}')


def test_deeply_nested_json_maps_to_value_error() -> None:
    # RecursionError (RuntimeError) must not escape the validator.
    depth = 20000
    nested = '{"x":' + "[" * depth + "]" * depth + "}"
    with pytest.raises(ValueError, match="nesting is too deep|valid JSON"):
        _validate_snapshot(nested)
