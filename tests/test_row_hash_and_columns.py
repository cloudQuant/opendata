"""Iter4 P0-03: collision-resistant row hashing and safe column names."""

from __future__ import annotations

from opendata.services.data_acquisition import _row_hash
from opendata.utils.helpers import clean_column_names, safe_column_name


class TestRowHashCollisionResistance:
    def test_separator_embedding_no_longer_collides(self):
        # The old "|".join scheme produced one hash for both of these rows.
        a = _row_hash(["a|b", "c"])
        b = _row_hash(["a", "b|c"])
        assert a != b

    def test_deterministic_for_identical_rows(self):
        values = ["600519", "2026-01-02", 100]
        assert _row_hash(values) == _row_hash(list(values))

    def test_distinct_values_distinct_hash(self):
        assert _row_hash(["x", "1"]) != _row_hash(["x", "2"])

    def test_returns_hex_md5_like_string(self):
        digest = _row_hash(["anything"])
        assert len(digest) == 32
        assert all(c in "0123456789abcdef" for c in digest)


class TestDigitLeadingColumnNames:
    def test_digit_leading_column_is_normalized_to_valid_identifier(self):
        # akshare "5日均线" -> non-identifier "5"; must become c_5.
        cleaned = clean_column_names(["5日均线", "2020"])
        for name in cleaned:
            # Every cleaned name must pass the SQL identifier validator (it
            # raises ValueError for names starting with a digit).
            safe_column_name(name)  # no exception -> valid identifier
            assert not name[0].isdigit()

    def test_regular_columns_unchanged_in_shape(self):
        cleaned = clean_column_names(["Symbol", "Trade Date"])
        assert all(name[0].isalpha() or name[0] == "_" for name in cleaned)
